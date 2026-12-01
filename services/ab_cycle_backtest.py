# -*- coding: utf-8 -*-
"""AB-cycle exit-horizon backtest (SHADOW research, no trading side effects).

Compares two exit schemes on an identical AB entry sample:

  * ``fixed7``   -- T+1 open buy, hold exactly 7 sessions, sell at 7th close.
  * ``adaptive`` -- T+1 open buy, core.adaptive_exit ATR four-band exit
                    (hard stop / armed trailing take-profit / time stop <=10).

Entry gate (daily AB, computed with data <= T only, no look-ahead):

  1. low position: |close_T / MA20_T - 1| <= 5%
  2. 3 consecutive days of large-order net buying: big_net_300k > 0 on
     T-2, T-1, T (stock_l2_daily_features)
  3. no chasing: pct_chg_T <= +5%
  4. exclusions: ST / delisting / suspended (vol=0) / amount < 50,000,000 CNY /
     fewer than 60 listed trading sessions
  5. execution: buy at the T+1 open (post-close candidate -> next-day layout)

Two evaluation levels are produced per variant:

  * ``signal_level`` -- every top-ranked candidate is taken independently with
    equal notional; the trade set is identical for both variants, so this is
    the clean exit-rule comparison.
  * ``portfolio``    -- equal-weight book capped at 5 names (1/5 each);
    faster exits recycle capital into more names, so the trade count differs.
    This level supplies the equal-weight equity curve and max drawdown.

Every signal inside ``--start/--end`` is counted; signals without enough forward
bars to close BOTH variants are dropped and reported (right-censored).

Exit *thresholds* come from ``core.adaptive_exit`` (``volatility_profile`` via
``profile_from_daily_rows`` and ``evaluate_exit``); the daily-bar fill ordering
(gap -> intraday touch -> close, peak from the prior day's high) mirrors
``services.zb_six_month_account_backtest.simulate`` because ``evaluate_exit`` is
written against an intraday tick price, not a daily bar. The exit rule itself
(threshold lines, arming, band table) is not re-implemented.

Read-only: never writes to PostgreSQL, never sends messages or orders.
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import statistics
import sys
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from datetime import date, datetime, time as dtime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.adaptive_exit import evaluate_exit, profile_from_daily_rows  # noqa: E402
from core.l2_pg import fetchall, fetchall_dict  # noqa: E402
from core.tushare_proxy import get_proxy  # noqa: E402

CACHE_DIR = ROOT / "tmp" / "bt_cache" / "daily"
FEATURE_TABLE = "stock_l2_daily_features"
REGIME_TABLE = "market_regime_daily"

INITIAL_CASH = 1_000_000.0
MAX_POSITIONS = 5
SLOT_RATIO = 1.0 / MAX_POSITIONS
COMMISSION_RATE = 0.00025
MIN_COMMISSION = 5.0
STAMP_DUTY_RATE = 0.0005
DEFAULT_SLIPPAGE = 0.001
LOT = 100
MIN_AMOUNT_YUAN = 50_000_000.0
MIN_LISTED_SESSIONS = 60
MA_WINDOW = 20
LOW_POSITION_TOL = 0.05
MAX_PCT_CHG = 5.0
FIXED_HOLD_SESSIONS = 7
MAX_FORWARD_SESSIONS = 10
EXIT_REASONS_STOP = ("adaptive_trailing_profit", "adaptive_hard_stop", "gap_stop")


def bare(value: object) -> str:
    return str(value or "").split(".")[0][:6]


def _ymd(value) -> str:
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y%m%d")
    return str(value)


def _dash(ymd: str) -> str:
    return f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"


# ----------------------------------------------------------------------------
# market data cache
# ----------------------------------------------------------------------------
def load_calendar() -> list[str]:
    pro = get_proxy()
    cal = pro.trade_cal(
        exchange="SSE", start_date="20240101", end_date="20261001", is_open="1"
    )
    return sorted(_ymd(x) for x in cal["cal_date"].tolist())


def ensure_daily_cache(dates: list[str], refresh: bool = False) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    pro = None
    fields = "ts_code,trade_date,open,high,low,close,pre_close,vol,amount,pct_chg"
    for i, day in enumerate(dates):
        path = CACHE_DIR / f"{day}.csv.gz"
        if path.exists() and not refresh:
            continue
        if pro is None:
            pro = get_proxy()
        frame = pro.daily(trade_date=day, fields=fields)
        text = "" if frame is None else frame.to_csv(index=False)
        with gzip.open(path, "wt", encoding="utf-8", newline="") as fh:
            fh.write(text)
        if (i + 1) % 20 == 0:
            print(f"  cached {i + 1}/{len(dates)} trading days", flush=True)


def load_prices(dates: list[str]) -> dict[str, dict[str, dict]]:
    prices: dict[str, dict[str, dict]] = defaultdict(dict)
    for day in dates:
        path = CACHE_DIR / f"{day}.csv.gz"
        if not path.exists():
            continue
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            fh.readline()
            for line in fh:
                parts = line.rstrip("\n").split(",")
                if len(parts) < 10:
                    continue
                try:
                    code = bare(parts[0])
                    bar = {
                        "open": float(parts[2]), "high": float(parts[3]),
                        "low": float(parts[4]), "close": float(parts[5]),
                        "pre_close": float(parts[6]), "vol": float(parts[7]),
                        "amount_yuan": float(parts[8]) * 1000.0,
                    }
                except (ValueError, IndexError):
                    continue
                prices[code][day] = bar
    return prices


def load_features(start: str, end: str) -> dict[tuple[str, str], dict]:
    rows = fetchall_dict(
        f"""SELECT trade_date, code, stock_name, pct_chg, big_net_300k,
                   total_turnover, completeness_status
            FROM {FEATURE_TABLE}
            WHERE trade_date BETWEEN %s AND %s""",
        (_dash(start), _dash(end)),
    )
    out = {}
    for row in rows:
        out[(bare(row["code"]), _ymd(row["trade_date"]))] = {
            "name": row["stock_name"] or "",
            "pct_chg": None if row["pct_chg"] is None else float(row["pct_chg"]),
            "big_net": None if row["big_net_300k"] is None else float(row["big_net_300k"]),
            "turnover": None if row["total_turnover"] is None else float(row["total_turnover"]),
            "complete": row["completeness_status"] == "COMPLETE",
        }
    return out


def load_regime(start: str, end: str) -> dict[str, str]:
    rows = fetchall(
        f"SELECT trade_date, regime FROM {REGIME_TABLE} WHERE trade_date BETWEEN %s AND %s",
        (_dash(start), _dash(end)),
    )
    return {_ymd(r[0]): r[1] for r in rows}


def load_list_dates() -> dict[str, str]:
    pro = get_proxy()
    basic = pro.stock_basic(exchange="", list_status="L", fields="ts_code,list_date")
    return {bare(r.get("ts_code")): _ymd(r.get("list_date")) for r in basic.to_dict("records")}


# ----------------------------------------------------------------------------
# indicators / signals
# ----------------------------------------------------------------------------
def build_ma20(prices) -> dict[str, dict[str, float]]:
    ma = {}
    for code, by_date in prices.items():
        window: deque = deque(maxlen=MA_WINDOW)
        series = {}
        for day in sorted(by_date):
            close = by_date[day]["close"]
            if close <= 0:
                continue
            window.append(close)
            if len(window) == MA_WINDOW:
                series[day] = sum(window) / MA_WINDOW
        ma[code] = series
    return ma


def listing_sessions(cal: list[str], list_date: str, day: str) -> int:
    return max(0, bisect_right(cal, day) - bisect_left(cal, list_date))


def generate_signals(dates, start, end, prices, ma20, feats, list_dates, cal):
    signals: dict[str, list[dict]] = defaultdict(list)
    diag = {"qualifying_signals": 0, "censored": 0, "data_missing": 0,
            "kept_top5": 0}
    last_i = len(dates) - 1
    for code, series in ma20.items():
        by_date = prices.get(code)
        if not by_date:
            continue
        listed = list_dates.get(code)
        for i, day in enumerate(dates):
            if day < start or day > end or i < 2:
                continue
            if day not in series or day not in by_date:
                continue
            f3 = [feats.get((code, dates[i - 2])), feats.get((code, dates[i - 1])),
                  feats.get((code, day))]
            if any(row is None or not row["complete"] for row in f3):
                diag["data_missing"] += 1
                continue
            big = [row["big_net"] for row in f3]
            if any(v is None or v <= 0 for v in big):
                continue
            pct = f3[-1]["pct_chg"]
            if pct is None or pct > MAX_PCT_CHG:
                continue
            bar = by_date[day]
            if bar["close"] <= 0 or abs(bar["close"] / series[day] - 1.0) > LOW_POSITION_TOL:
                continue
            name = f3[-1]["name"] or ""
            if "ST" in name or "退" in name:
                continue
            if bar["vol"] <= 0 or bar["amount_yuan"] < MIN_AMOUNT_YUAN:
                continue
            if not listed or listing_sessions(cal, listed, day) < MIN_LISTED_SESSIONS:
                continue
            diag["qualifying_signals"] += 1
            entry_i = i + 1
            if entry_i + MAX_FORWARD_SESSIONS > last_i:
                diag["censored"] += 1
                continue
            signals[day].append({
                "code": code, "signal_index": i, "entry_index": entry_i,
                "rank": sum(big), "big3": sum(big), "pct_chg": pct,
                "close": bar["close"], "ma20": series[day],
            })
    top = {}
    for day, rows in signals.items():
        rows.sort(key=lambda r: (-r["rank"], r["code"]))
        top[day] = rows[:MAX_POSITIONS]
        diag["kept_top5"] += len(top[day])
    return top, diag


# ----------------------------------------------------------------------------
# exit engine (thresholds from core.adaptive_exit)
# ----------------------------------------------------------------------------
def build_profile(dates, prices, code, signal_index, entry_date) -> dict:
    rows = []
    by_date = prices.get(code) or {}
    for day in dates[max(0, signal_index - 30):signal_index + 1]:
        bar = by_date.get(day)
        if not bar or bar["pre_close"] <= 0:
            continue
        rows.append({"trade_date": datetime.strptime(day, "%Y%m%d").date(),
                     "high": bar["high"], "low": bar["low"],
                     "pre_close": bar["pre_close"]})
    profile, _ = profile_from_daily_rows(rows, entry_date)
    return profile


def _advance_adaptive(profile, entry_price, peak_prior, stop_mult, held, day, bar):
    """One daily-bar step of the core ATR exit. Peak uses only prior-day data."""
    state = {
        "entry_price": entry_price,
        "peak_price": max(peak_prior, entry_price),
        "hard_stop_pct": profile["hard_stop_pct"] * stop_mult,
        "arm_pct": profile["arm_pct"],
        "trail_pct": profile["trail_pct"],
        "max_hold_sessions": profile["max_hold_sessions"],
        "entry_date_reliable": True,
    }
    now = datetime.combine(datetime.strptime(day, "%Y%m%d").date(), dtime(15, 0))
    # Probe at the prior peak: cannot trigger, but exposes the exact
    # hard-stop / trailing lines computed by core.adaptive_exit.
    lines = evaluate_exit(state, state["peak_price"], held, now)
    hard = lines["hard_stop_price"]
    trail = lines["trail_price"]
    stop = max(hard, trail) if trail is not None else hard
    if bar["open"] <= stop:                      # gap through the stop
        return "gap_stop", bar["open"]
    breach = evaluate_exit(state, bar["low"], held, now)
    if breach["reason"] in ("adaptive_trailing_profit", "adaptive_hard_stop"):
        return breach["reason"], stop
    if held >= int(state["max_hold_sessions"]):
        return "max_hold", bar["close"]
    return None, None


# ----------------------------------------------------------------------------
# simulation: signal level (identical trade set) and portfolio level
# ----------------------------------------------------------------------------
def simulate_signal_level(dates, signals, prices, *, exit_mode, stop_mult=1.0,
                          slippage=DEFAULT_SLIPPAGE, fixed_hold=FIXED_HOLD_SESSIONS):
    date_index = {d: i for i, d in enumerate(dates)}
    trades = []
    for day, rows in signals.items():
        for sig in rows:
            code = sig["code"]
            ei = sig["entry_index"]
            entry_day = dates[ei]
            ebar = prices.get(code, {}).get(entry_day)
            if not ebar or ebar["open"] <= 0:
                continue
            entry_price = ebar["open"] * (1 + slippage)
            profile = build_profile(
                dates, prices, code, sig["signal_index"],
                datetime.strptime(entry_day, "%Y%m%d").date())
            peak = ebar["high"]
            exit_price = reason = None
            held = 0
            for j in range(ei + 1, len(dates)):
                held = j - ei
                bar = prices.get(code, {}).get(dates[j])
                if not bar:
                    continue
                if exit_mode == "fixed":
                    if held >= fixed_hold:
                        exit_price, reason = bar["close"], "fixed_close"
                        break
                    peak = max(peak, bar["high"])
                else:
                    reason, exit_price = _advance_adaptive(
                        profile, entry_price, peak, stop_mult, held, dates[j], bar)
                    if exit_price is not None:
                        break
                    peak = max(peak, bar["high"])
            if exit_price is None:
                continue
            sell_price = exit_price * (1 - slippage)
            ret = (sell_price * (1 - COMMISSION_RATE - STAMP_DUTY_RATE)) / \
                  (entry_price * (1 + COMMISSION_RATE)) - 1.0
            trades.append({
                "code": code, "entry_date": entry_day, "exit_date": dates[j],
                "entry_price": entry_price, "exit_price": sell_price,
                "reason": reason, "hold_sessions": held,
                "return_pct": ret * 100.0, "pnl": ret * 100.0,
                "regime": sig.get("regime"), "band": profile.get("band"),
                "atr_pct": profile.get("atr_pct"),
            })
    return {"trades": trades}


def simulate_portfolio(dates, signals, prices, *, exit_mode, stop_mult=1.0,
                       slippage=DEFAULT_SLIPPAGE, fixed_hold=FIXED_HOLD_SESSIONS):
    cash = INITIAL_CASH
    positions: dict[str, dict] = {}
    trades = []
    equity_curve = []
    first_entry = None
    for i, day in enumerate(dates):
        for code, pos in list(positions.items()):
            if i <= pos["entry_index"]:
                continue
            bar = prices.get(code, {}).get(day)
            if not bar:
                continue
            held = i - pos["entry_index"]
            if exit_mode == "fixed":
                if held >= fixed_hold:
                    exit_price, reason = bar["close"], "fixed_close"
                else:
                    exit_price, reason = None, None
            else:
                reason, exit_price = _advance_adaptive(
                    pos["profile"], pos["entry_price"], pos["peak"],
                    stop_mult, held, day, bar)
            if exit_price is None:
                pos["peak"] = max(pos["peak"], bar["high"])
                continue
            sell_price = exit_price * (1 - slippage)
            gross = pos["qty"] * sell_price
            fee = max(MIN_COMMISSION, gross * COMMISSION_RATE) + gross * STAMP_DUTY_RATE
            cash += gross - fee
            pnl = gross - fee - pos["entry_outlay"]
            trades.append({
                "code": code, "entry_date": pos["entry_date"], "exit_date": day,
                "entry_price": pos["entry_price"], "exit_price": sell_price,
                "reason": reason, "hold_sessions": held, "qty": pos["qty"],
                "pnl": pnl, "return_pct": pnl / pos["entry_outlay"] * 100.0,
                "regime": pos["regime"], "band": pos["profile"].get("band"),
                "atr_pct": pos["profile"].get("atr_pct"),
            })
            del positions[code]

        pending = signals.get(dates[i - 1], []) if i else []
        if pending:
            mark_equity = cash + sum(
                p["qty"] * prices.get(c, {}).get(day, {}).get("close", p["entry_price"])
                for c, p in positions.items())
            for sig in pending:
                code = sig["code"]
                if len(positions) >= MAX_POSITIONS or code in positions:
                    continue
                bar = prices.get(code, {}).get(day)
                if not bar or bar["open"] <= 0:
                    continue
                buy_price = bar["open"] * (1 + slippage)
                budget = min(mark_equity * SLOT_RATIO, cash)
                qty = math.floor((budget - MIN_COMMISSION) / buy_price / LOT) * LOT
                if qty <= 0:
                    continue
                gross = qty * buy_price
                fee = max(MIN_COMMISSION, gross * COMMISSION_RATE)
                if gross + fee > cash:
                    continue
                cash -= gross + fee
                if first_entry is None:
                    first_entry = i
                positions[code] = {
                    "qty": qty, "entry_price": buy_price, "entry_outlay": gross + fee,
                    "entry_date": day, "entry_index": i, "peak": bar["high"],
                    "regime": sig.get("regime"),
                    "profile": build_profile(
                        dates, prices, code, sig["signal_index"],
                        datetime.strptime(day, "%Y%m%d").date()),
                }
        equity = cash + sum(
            p["qty"] * prices.get(c, {}).get(day, {}).get("close", p["entry_price"])
            for c, p in positions.items())
        equity_curve.append((day, equity))

    curve = equity_curve[first_entry:] if first_entry is not None else equity_curve
    peak, max_dd = 0.0, 0.0
    for _, equity in curve:
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1.0)
    final_equity = equity_curve[-1][1] if equity_curve else INITIAL_CASH
    return {
        "trades": trades,
        "equity_curve": [{"date": d, "equity": round(e, 2)} for d, e in curve],
        "ending_equity": round(final_equity, 2),
        "total_return_pct": round((final_equity / INITIAL_CASH - 1.0) * 100.0, 3),
        "max_drawdown_pct": round(max_dd * 100.0, 3),
        "open_positions": len(positions),
    }


# ----------------------------------------------------------------------------
# metrics
# ----------------------------------------------------------------------------
def stats(trades: list[dict]) -> dict:
    n = len(trades)
    if n == 0:
        return {"n": 0}
    rets = [t["return_pct"] for t in trades]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    gross_win = sum(wins)
    gross_loss = -sum(losses)
    holds = [t["hold_sessions"] for t in trades]
    reasons: dict[str, int] = defaultdict(int)
    for t in trades:
        reasons[t["reason"]] += 1
    out = {
        "n": n,
        "win_rate": round(len(wins) / n, 4),
        "profit_factor": round(gross_win / gross_loss, 4) if gross_loss > 0 else None,
        "avg_return_pct": round(statistics.fmean(rets), 4),
        "median_return_pct": round(statistics.median(rets), 4),
        "max_win_pct": round(max(rets), 3),
        "max_loss_pct": round(min(rets), 3),
        "hold_sessions_min": min(holds),
        "hold_sessions_median": statistics.median(holds),
        "hold_sessions_max": max(holds),
        "avg_hold_sessions": round(statistics.fmean(holds), 2),
        "exit_reasons": dict(sorted(reasons.items())),
    }
    if all("pnl" in t for t in trades):
        out["sum_pnl"] = round(sum(t["pnl"] for t in trades), 2)
    return out


def grouped(trades, key) -> dict:
    buckets: dict[str, list[dict]] = defaultdict(list)
    for t in trades:
        buckets[str(key(t))].append(t)
    return {k: stats(v) for k, v in sorted(buckets.items())}


def monthly_returns(equity_curve: list[dict]) -> dict:
    month_end = {}
    for row in equity_curve:
        month_end[row["date"][:6]] = row["equity"]
    out, prev = {}, INITIAL_CASH
    for month in sorted(month_end):
        out[month] = round((month_end[month] / prev - 1.0) * 100.0, 3)
        prev = month_end[month]
    return out


def build_variant(dates, signals, prices, *, exit_mode, stop_mult, slippage):
    sig = simulate_signal_level(dates, signals, prices, exit_mode=exit_mode,
                                stop_mult=stop_mult, slippage=slippage)
    port = simulate_portfolio(dates, signals, prices, exit_mode=exit_mode,
                              stop_mult=stop_mult, slippage=slippage)
    return {
        "exit_mode": exit_mode, "stop_mult": stop_mult,
        "slippage_per_side": slippage,
        "signal_level": {
            "overall": stats(sig["trades"]),
            "by_entry_month": grouped(sig["trades"], lambda t: t["entry_date"][:6]),
            "by_regime": grouped(sig["trades"], lambda t: t["regime"] or "unknown"),
            "by_band": grouped(sig["trades"], lambda t: t["band"] or "n/a"),
        },
        "portfolio": {
            "overall": stats(port["trades"]),
            "total_return_pct": port["total_return_pct"],
            "max_drawdown_pct": port["max_drawdown_pct"],
            "ending_equity": port["ending_equity"],
            "open_positions": port["open_positions"],
            "monthly_return_pct": monthly_returns(port["equity_curve"]),
            "by_entry_month": grouped(port["trades"], lambda t: t["entry_date"][:6]),
            "by_regime": grouped(port["trades"], lambda t: t["regime"] or "unknown"),
            "equity_curve": port["equity_curve"],
        },
        "trades_signal": sig["trades"],
    }


def isoos(trades, cut_date) -> dict:
    return {"cut_date": cut_date,
            "in_sample": stats([t for t in trades if t["entry_date"] < cut_date]),
            "out_sample": stats([t for t in trades if t["entry_date"] >= cut_date])}


# ----------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="AB-cycle exit horizon backtest")
    ap.add_argument("--start", default="20260202")
    ap.add_argument("--end", default="20260928")
    ap.add_argument("--slippage", type=float, default=DEFAULT_SLIPPAGE)
    ap.add_argument("--exit-mode", choices=["both", "fixed7", "adaptive"], default="both")
    ap.add_argument("--refresh-cache", action="store_true")
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--out-json", default="reports/ab_cycle_backtest_20260929.json")
    args = ap.parse_args()

    print("[1/6] calendar + daily cache", flush=True)
    cal = load_calendar()
    window = [d for d in cal if "20260101" <= d <= args.end]
    if not args.no_fetch:
        ensure_daily_cache(window, refresh=args.refresh_cache)
    dates = [d for d in window if (CACHE_DIR / f"{d}.csv.gz").exists()]
    print(f"  cached days: {len(dates)} ({dates[0]}..{dates[-1]})", flush=True)

    print("[2/6] load prices / features / regime", flush=True)
    prices = load_prices(dates)
    feats = load_features(args.start, args.end)
    regime = load_regime(args.start, args.end)
    list_dates = load_list_dates()

    print("[3/6] indicators + signals", flush=True)
    ma20 = build_ma20(prices)
    signals, diag = generate_signals(dates, args.start, args.end, prices, ma20,
                                     feats, list_dates, cal)
    for day, rows in signals.items():
        for sig in rows:
            sig["regime"] = regime.get(day)
    print(f"  signals: {diag}", flush=True)

    print("[4/6] simulate variants", flush=True)
    results = {}
    if args.exit_mode in ("both", "fixed7"):
        results["fixed7"] = build_variant(dates, signals, prices, exit_mode="fixed",
                                          stop_mult=1.0, slippage=args.slippage)
    if args.exit_mode in ("both", "adaptive"):
        results["adaptive"] = build_variant(dates, signals, prices, exit_mode="adaptive",
                                            stop_mult=1.0, slippage=args.slippage)

    print("[5/6] sensitivity + IS/OOS", flush=True)
    stop_sensitivity = {
        f"{m}x": build_variant(dates, signals, prices, exit_mode="adaptive",
                               stop_mult=m, slippage=args.slippage)["signal_level"]["overall"]
        for m in (0.5, 1.0, 1.5)
    }
    slip_sensitivity = {
        f"{s * 100:.1f}pct": {
            name: build_variant(
                dates, signals, prices,
                exit_mode=("fixed" if name == "fixed7" else "adaptive"),
                stop_mult=1.0, slippage=s)["signal_level"]["overall"]
            for name in results
        } for s in (0.001, 0.002)
    }
    cut_date = dates[int(len(dates) * 2 / 3)]
    is_oos = {name: isoos(res["trades_signal"], cut_date) for name, res in results.items()}

    print("[6/6] write outputs", flush=True)
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "spec": {
            "start": args.start, "end": args.end,
            "entry": "T+1 open after AB daily gate (low + 3d big net buy + no chase)",
            "ranking": "sum(big_net_300k over T-2..T), desc; tie-break code",
            "exits": {"fixed7": "hold 7 sessions, sell 7th close",
                      "adaptive": "core.adaptive_exit ATR 4-band (hard stop/trail/time <=10)"},
            "costs": {"commission_per_side": COMMISSION_RATE,
                      "min_commission": MIN_COMMISSION,
                      "stamp_duty_sell": STAMP_DUTY_RATE,
                      "slippage_per_side": args.slippage},
            "account": {"initial_cash": INITIAL_CASH, "max_positions": MAX_POSITIONS,
                        "weight": "equal (1/5 of equity)"},
        },
        "diagnostics": diag,
        "dates": {"first": dates[0], "last": dates[-1], "n_days": len(dates)},
        "variants": results,
        "stop_mult_sensitivity": stop_sensitivity,
        "slippage_sensitivity": slip_sensitivity,
        "is_oos_split": is_oos,
    }
    out = ROOT / args.out_json
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  wrote {out}")

    for name, res in results.items():
        print(f"\n== {name} · signal_level ==")
        print(json.dumps(res["signal_level"]["overall"], ensure_ascii=False, indent=2))
        print(f"== {name} · portfolio ==")
        print(json.dumps({k: res["portfolio"][k] for k in
                          ("total_return_pct", "max_drawdown_pct", "ending_equity",
                           "open_positions")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
