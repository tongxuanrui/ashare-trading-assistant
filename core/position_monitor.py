# -*- coding: utf-8 -*-
"""持仓监控：PostgreSQL 实时 L2、价格风控与降噪告警。"""
from __future__ import annotations

import logging
import os
import sys
import time
import ctypes
from datetime import datetime, timedelta

import requests


if (
    __name__ == "__main__"
    and sys.stdout is not None
    and hasattr(sys.stdout, "reconfigure")
):
    sys.stdout.reconfigure(encoding="utf-8", write_through=True)

from core.config_center import get_config
from core.adaptive_exit import monitor_position as monitor_adaptive_exit
from core.l2_pg import fetchone
from core.tushare_proxy import get_proxy


logger = logging.getLogger("position_monitor")

INTERVAL = 300
PRO = get_proxy()

SELL_PRESSURE_RATIO = 60.0
SELL_PRESSURE_NET_SELL = 3_000_000
SELL_PRESSURE_BIG_NET_SELL = 3_000_000
SELL_PRESSURE_COOLDOWN = timedelta(minutes=15)
L2_STALE_SECONDS = 180

_STATE_KEYS = (
    "alarm_b",
    "alarm_bbo",
    "baseline_ready",
    "last_sell_pressure_alert_at",
    "weak_cnt",
    "cum_bp",
)
_single_cycle_holdings: dict[str, dict] = {}
_single_cycle_date = None


class AlreadyRunning(RuntimeError):
    pass


class SingleInstance:
    """Prevent manual and scheduled launchers from duplicating alerts."""

    def __init__(self, name: str = "OpenClawPositionMonitorPrimary"):
        self.name = name
        self.handle = None

    def acquire(self) -> None:
        if os.name != "nt":
            return
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        self.handle = kernel32.CreateMutexW(None, False, f"Global\\{self.name}")
        if not self.handle:
            raise OSError("CreateMutexW failed")
        if kernel32.GetLastError() == 183:
            kernel32.CloseHandle(self.handle)
            self.handle = None
            raise AlreadyRunning("another position monitor is already running")

    def release(self) -> None:
        if self.handle and os.name == "nt":
            ctypes.windll.kernel32.ReleaseMutex(self.handle)
            ctypes.windll.kernel32.CloseHandle(self.handle)
            self.handle = None


def _time_key(value: datetime) -> int:
    """Convert local exchange time to the feed's HHMMSSmmm integer format."""
    return (
        value.hour * 10_000_000
        + value.minute * 100_000
        + value.second * 1_000
        + value.microsecond // 1_000
    )


def is_l2_fresh(
    latest_at,
    now: datetime | None = None,
    max_age_seconds: int = L2_STALE_SECONDS,
) -> bool:
    """A frozen per-stock stream must never create momentum alerts."""
    if latest_at is None:
        return False
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    if latest_at.tzinfo is None:
        latest_at = latest_at.replace(tzinfo=now.tzinfo)
    age = (now - latest_at.astimezone(now.tzinfo)).total_seconds()
    return -30 <= age <= max_age_seconds


def is_trading_day(value=None) -> bool:
    value = value or datetime.now().date()
    try:
        from core.trading_calendar import is_trade_day

        return bool(is_trade_day(value))
    except Exception:
        return value.weekday() < 5


def push_alarm(msg: str) -> bool:
    # All holding-risk messages use the audited queue.  Keep the business
    # decision and original text unchanged; only centralize delivery.
    # Fallback: the webhook egress on this host is unreliable (dead local
    # proxy 127.0.0.1:7892 -> WinError 10061, and the legacy custom bot
    # returns 19007 "Bot Not Enabled"); on 2026-10-27 a 09:55:08 reduce
    # advisory expired undelivered.  When the queue worker is not provably
    # healthy we therefore push straight through the Feishu app API.
    from core.notification_gateway import enqueue_text, is_dispatcher_healthy

    queued = enqueue_text(
        msg,
        source="position_monitor",
        event_type="holding_risk",
        severity="critical",
        max_age_seconds=5 * 60,
    )
    if not queued:
        logger.error("position alert queue write failed")

    try:
        worker_ok = bool(queued) and is_dispatcher_healthy()
    except Exception:
        worker_ok = False
    if not worker_ok:
        try:
            from core.feishu_direct import send_text

            reply = send_text(msg)
            if reply.get("code") == 0:
                logger.info("position alert delivered direct to Feishu DM")
                return True
            logger.error("direct Feishu push rejected: %s", reply)
        except Exception:
            logger.exception("direct Feishu push failed")
    return queued

    # Legacy direct webhook / PushPlus delivery remains below temporarily for
    # source-history readability but is unreachable by design.
    webhook = os.getenv("FEISHU_WEBHOOK") or get_config("FEISHU_WEBHOOK", "")
    pushplus = os.getenv("PUSHPLUS_TOKEN") or get_config("PUSHPLUS_TOKEN", "")
    delivered = False
    try:
        if webhook:
            requests.post(
                webhook,
                json={"msg_type": "text", "content": {"text": msg}},
                timeout=5,
            ).raise_for_status()
            delivered = True
        if pushplus:
            requests.post(
                "https://www.pushplus.plus/send",
                json={
                    "token": pushplus,
                    "title": "持仓告警",
                    "content": msg,
                },
                timeout=5,
            ).raise_for_status()
            delivered = True
    except Exception:
        logger.exception("position alert delivery failed")
    if not webhook and not pushplus:
        logger.error("position alert not delivered: no push channel configured")
    return delivered


def _new_holding_state(row: dict) -> dict:
    available = row.get("available_quantity")
    availability_stamp = row.get("confirmed_at") or row.get("updated_at")
    return {
        "owner": row.get("owner") or "default",
        "name": row.get("name") or row["code"],
        "cost": row.get("cost_price") or 0,
        "quantity": int(row.get("quantity") or row.get("shares") or 0),
        "entry_date": row.get("entry_date"),
        "available_quantity": (
            int(available) if available is not None else None
        ),
        "availability_as_of": str(availability_stamp or "")[:10],
        "alarm_b": 0,
        "alarm_bbo": 0,
        "baseline_ready": False,
        "last_sell_pressure_alert_at": None,
        "weak_cnt": 0,
        "cum_bp": [],
    }


def t1_alerts_suppressed(info: dict, now: datetime | None = None) -> bool:
    """Silence sell alerts only for positions confirmed unsellable today."""
    now = now or datetime.now().astimezone()
    return (
        info.get("available_quantity") == 0
        and info.get("availability_as_of") == now.date().isoformat()
    )


def holding_alert_name(info: dict, now: datetime | None = None) -> str:
    """Monitor every holding, but label positions that cannot be sold today."""
    if t1_alerts_suppressed(info, now):
        return f"{info['name']}｜T+1今日不可卖"
    return info["name"]


def load_holdings(db=None) -> dict[str, dict]:
    from core.current_position_store import get_positions

    rows = get_positions(owner=None)
    if not rows:
        from core.l2_pg import fetchall

        rows = [
            {
                "code": code,
                "cost_price": cost,
                "name": name,
                "shares": shares,
                "updated_at": updated_at,
            }
            for code, cost, name, shares, updated_at in fetchall(
                "SELECT code,cost_price,name,shares,updated_at "
                "FROM current_holdings WHERE shares>0"
            )
        ]
    return {
        str(row["code"]).split(".")[0]: _new_holding_state(row)
        for row in rows
    }


def refresh_holdings(previous=None) -> dict[str, dict]:
    """Reload positions intraday without discarding rolling alert state."""
    previous = previous or {}
    latest = load_holdings()
    for code, info in latest.items():
        old = previous.get(code)
        if not old:
            continue
        for key in _STATE_KEYS:
            if key in old:
                info[key] = old[key]
    return latest


def check_slice(db, code, td, t_start, t_end):
    """Return B/S amount statistics for one exchange-time window."""
    row = fetchone(
        """
        SELECT COUNT(*) FILTER (WHERE bs_flag IN ('B','S')),
               COALESCE(SUM(trade_amount) FILTER (WHERE bs_flag='B'),0),
               COALESCE(SUM(trade_amount) FILTER (WHERE bs_flag='S'),0),
               COALESCE(SUM(trade_amount) FILTER (WHERE bs_flag='B'),0)
                 - COALESCE(SUM(trade_amount) FILTER (WHERE bs_flag='S'),0),
               COUNT(*) FILTER (
                 WHERE bs_flag IN ('B','S') AND buy_no>0 AND sell_no>0
               ),
               COUNT(*) FILTER (
                 WHERE buy_no>0 AND sell_no>0 AND (
                   (bs_flag='B' AND buy_no<=sell_no)
                   OR (bs_flag='S' AND sell_no<=buy_no)
                 )
               )
        FROM l2_trans
        WHERE code=%s AND trade_date=%s
          AND trade_time::bigint>=%s AND trade_time::bigint<%s
        """,
        (code, td, t_start, t_end),
    )
    if not row or not row[0]:
        return None
    buy_amount = row[1] or 0
    sell_amount = row[2] or 0
    buy_pct = (
        buy_amount * 100.0 / (buy_amount + sell_amount)
        if buy_amount + sell_amount
        else 50
    )
    return (
        row[0],
        buy_amount,
        round(buy_pct, 1),
        sell_amount,
        row[3] or 0,
        row[3] or 0,
        direction_quality_ok(
            row[0],
            row[4] if len(row) > 4 else None,
            row[5] if len(row) > 5 else None,
        ),
    )


def direction_quality_ok(total, comparable=None, mismatches=None) -> bool:
    """Reject directional conclusions when order sequence cannot verify B/S."""
    if comparable is None or mismatches is None:
        return True
    total = int(total or 0)
    comparable = int(comparable or 0)
    mismatches = int(mismatches or 0)
    return total > 0 and comparable / total >= 0.95 and mismatches == 0


def is_sell_pressure(data: dict) -> bool:
    """Require material amount pressure; raw S counts alone are noise."""
    return (
        data["sell_ratio_30s"] >= SELL_PRESSURE_RATIO
        and data["net_sell_30s"] >= SELL_PRESSURE_NET_SELL
        and data["big_net_sell_30s"] >= SELL_PRESSURE_BIG_NET_SELL
    )


def sell_pressure_alert_due(info: dict, data: dict, now: datetime) -> bool:
    if not is_sell_pressure(data):
        return False
    last = info.get("last_sell_pressure_alert_at")
    if last is not None and now - last < SELL_PRESSURE_COOLDOWN:
        return False
    info["last_sell_pressure_alert_at"] = now
    return True


def check_stock(db, code, info):
    td = datetime.now().strftime("%Y-%m-%d")
    row = fetchone(
        """
        SELECT COUNT(*) FILTER (WHERE bs_flag IN ('B','S')),
               COUNT(*) FILTER (WHERE bs_flag='C'),
               COUNT(*) FILTER (WHERE bs_flag='B'),
               COUNT(*) FILTER (WHERE bs_flag='S'),
               COALESCE(SUM(trade_amount) FILTER (WHERE bs_flag='B'),0),
               COALESCE(SUM(trade_amount) FILTER (WHERE bs_flag='S'),0),
               COALESCE(SUM(trade_amount) FILTER
                 (WHERE bs_flag='B' AND trade_amount>=300000),0),
               COALESCE(SUM(trade_amount) FILTER
                 (WHERE bs_flag='S' AND trade_amount>=300000),0),
               MAX(created_at) FILTER (WHERE bs_flag IN ('B','S'))
        FROM l2_trans WHERE code=%s AND trade_date=%s
        """,
        (code, td),
    )
    if not row or not row[0]:
        return None

    total = int(row[0] or 0)
    cancel_total = int(row[1] or 0)
    buy_amount = float(row[4] or 0)
    sell_amount = float(row[5] or 0)
    amount = buy_amount + sell_amount
    buy_pct = buy_amount * 100.0 / amount if amount else 50.0

    now = datetime.now().astimezone()
    now_t = _time_key(now)
    t_30s = _time_key(now - timedelta(seconds=30))
    window = fetchone(
        """
        SELECT COUNT(*) FILTER (WHERE bs_flag='B'),
               COUNT(*) FILTER (WHERE bs_flag='S'),
               COALESCE(SUM(trade_amount) FILTER (WHERE bs_flag='B'),0),
               COALESCE(SUM(trade_amount) FILTER (WHERE bs_flag='S'),0),
               COALESCE(SUM(trade_amount) FILTER
                 (WHERE bs_flag='B' AND trade_amount>=300000),0),
               COALESCE(SUM(trade_amount) FILTER
                 (WHERE bs_flag='S' AND trade_amount>=300000),0)
        FROM l2_trans
        WHERE code=%s AND trade_date=%s
          AND trade_time::bigint>=%s AND trade_time::bigint<=%s
        """,
        (code, td, t_30s, now_t),
    ) or (0, 0, 0, 0, 0, 0)

    b30, s30, ba30, sa30, big_b30, big_s30 = (
        value or 0 for value in window
    )
    amount30 = ba30 + sa30
    sell_ratio_30s = sa30 * 100.0 / amount30 if amount30 else 0

    return {
        "bp": round(buy_pct, 1),
        "net": buy_amount - sell_amount,
        "big_b": float(row[6] or 0),
        "big_s": float(row[7] or 0),
        "b_count_30s": b30,
        "s_count_30s": s30,
        "sell_ratio_30s": round(sell_ratio_30s, 1),
        "net_sell_30s": sa30 - ba30,
        "big_net_sell_30s": big_s30 - big_b30,
        "total": total,
        "cancel_total": cancel_total,
        "latest_at": row[8],
        "fresh": is_l2_fresh(row[8], now),
    }


def check_price(code, info):
    try:
        ts_code = code + (".SH" if code.startswith("6") else ".SZ")
        frame = PRO.rt_k(ts_code=ts_code)
        if frame is None or frame.empty:
            return None, None
        close = float(frame.iloc[0]["close"])
        cost = float(info.get("cost") or 0)
        if cost <= 0:
            return close, None
        return close, (close / cost - 1) * 100
    except Exception:
        logger.exception("realtime quote failed for %s", code)
        return None, None


def format_adaptive_exit_alert(name: str, close: float, decision: dict) -> str:
    """Render the audited +19.578% exit rule without implying auto execution."""
    action = (
        "今日T+1不可卖，仅作风险提示"
        if not decision.get("sellable", True)
        else "建议按自适应退出计划执行，并核对可卖数量"
    )
    common = (
        f"成本{decision['entry_price']:.2f}，现价{close:.2f}，"
        f"历史峰值{decision['peak_price']:.2f}，"
        f"波动档{decision['band']}（ATR {decision['atr_pct']:.2f}%）"
    )
    if decision["reason"] == "adaptive_hard_stop":
        detail = (
            f"触发自适应硬止损{decision['trigger_price']:.2f}"
            f"（成本回撤{decision['hard_stop_pct'] * 100:.1f}%）"
        )
    elif decision["reason"] == "adaptive_trailing_profit":
        detail = (
            f"盈利达到{decision['arm_pct'] * 100:.1f}%后，"
            f"触发峰值回撤{decision['trail_pct'] * 100:.1f}%的移动止盈线"
            f"{decision['trigger_price']:.2f}"
        )
    else:
        detail = (
            f"已持有{decision['held_sessions']}个后续交易日，"
            "达到最长10个交易日退出条件"
        )
    return f"[{name}] {detail}；{common}。{action}"


def check(db, holdings):
    if not holdings:
        print("  无持仓")
        return []

    alarms = []
    for code, info in holdings.items():
        moment = datetime.now().astimezone()
        close, pct = check_price(code, info)
        if close is not None:
            try:
                adaptive = monitor_adaptive_exit(
                    code=code,
                    info=info,
                    current_price=close,
                    now=moment,
                    pro=PRO,
                )
                if adaptive:
                    alarms.append(
                        format_adaptive_exit_alert(
                            holding_alert_name(info, moment), close, adaptive
                        )
                    )
            except Exception:
                # Exit protection is fail-closed: never invent a threshold and
                # never stop the remaining holding/L2 checks.
                logger.exception("adaptive exit evaluation failed for %s", code)
        data = check_stock(db, code, info)
        if not data:
            continue
        if not data["fresh"]:
            print(f"  {info['name']}: L2数据已停止更新，跳过本轮告警")
            continue

        name = holding_alert_name(info, moment)
        full_day_bp = data["bp"]
        total = data["total"]
        td = datetime.now().strftime("%Y-%m-%d")
        now_t = _time_key(moment)

        t5 = _time_key(moment - timedelta(minutes=5))
        t10 = _time_key(moment - timedelta(minutes=10))
        t30 = _time_key(moment - timedelta(minutes=30))
        current5 = check_slice(db, code, td, t5, now_t)
        previous5 = check_slice(db, code, td, t10, t5)
        recent30 = check_slice(db, code, td, t30, now_t)
        rolling_bp = recent30[2] if recent30 else None

        if (
            current5
            and previous5
            and current5[6]
            and previous5[6]
            and previous5[2] >= 55
            and current5[2] <= 48
            and current5[5] < 0
        ):
            previous_amount = previous5[1] + previous5[3]
            current_amount = current5[1] + current5[3]
            volume_ratio = (
                current_amount / previous_amount if previous_amount else 0
            )
            if volume_ratio < 0.2:
                alarms.append(
                    f"[{name}] 5分钟缩量回落（仅观察）："
                    f"前窗成交{previous_amount/10000:.0f}万，"
                    f"当前窗成交{current_amount/10000:.0f}万"
                    f"（前窗的{volume_ratio*100:.0f}%），"
                    f"净额{current5[5]/10000:+.0f}万；"
                    f"B% {previous5[2]:.0f}%→{current5[2]:.0f}%仅作结构参考"
                )
            else:
                alarms.append(
                    f"[{name}] 5分钟资金转弱："
                    f"当前窗买{current5[1]/10000:.0f}万/"
                    f"卖{current5[3]/10000:.0f}万，"
                    f"净额{current5[5]/10000:+.0f}万；"
                    f"B% {previous5[2]:.0f}%→{current5[2]:.0f}%，建议复核"
                )

        if (
            rolling_bp is not None
            and recent30[6]
            and info["alarm_b"] > 0
            and rolling_bp < info["alarm_b"] - 3
            and total > 100
        ):
            alarms.append(
                f"[{name}] 30分钟B%下降："
                f"{info['alarm_b']:.0f}%→{rolling_bp:.0f}%"
            )

        if (
            data["big_s"] > data["big_b"] * 1.2
            and data["big_s"] - data["big_b"] >= SELL_PRESSURE_BIG_NET_SELL
            and info.get("baseline_ready", False)
            and info["alarm_bbo"] == 0
            and total > 50
        ):
            alarms.append(
                f"[{name}] 全天大单净卖出明显："
                f"卖{data['big_s']/10000:.0f}万，"
                f"买{data['big_b']/10000:.0f}万"
            )

        if sell_pressure_alert_due(info, data, moment):
            alarms.append(
                f"[{name}] 30秒卖压确认：卖出金额占比"
                f"{data['sell_ratio_30s']:.0f}%，"
                f"净卖{data['net_sell_30s']/10000:.0f}万，"
                f"大单净卖{data['big_net_sell_30s']/10000:.0f}万"
            )

        if rolling_bp is not None and recent30[6]:
            info["alarm_b"] = rolling_bp
        info["alarm_bbo"] = 1 if data["big_s"] > data["big_b"] else 0
        info["baseline_ready"] = True

        # “连续弱势”使用滚动30分钟窗口，不拿全天累计值冒充短线动量。
        if rolling_bp is not None and recent30[6]:
            info["cum_bp"].append(rolling_bp)
            if rolling_bp < 48 and recent30[5] < 0:
                info["weak_cnt"] += 1
            else:
                info["weak_cnt"] = 0
            if info["weak_cnt"] == 3:
                alarms.append(
                    f"[{name}] 最近30分钟持续偏弱，已连续15分钟确认"
                )
            elif info["weak_cnt"] == 6:
                alarms.append(
                    f"[{name}] 最近30分钟持续偏弱，已连续30分钟确认，"
                    "建议评估减仓"
                )
            if len(info["cum_bp"]) >= 6:
                first = info["cum_bp"][-6]
                last = info["cum_bp"][-1]
                recent = info["cum_bp"][-6:]
                if first - last >= 5 and max(recent) - min(recent) < 8:
                    alarms.append(
                        f"[{name}] 30分钟B%持续阴跌 "
                        f"{first:.0f}%→{last:.0f}%"
                    )
            if len(info["cum_bp"]) > 12:
                info["cum_bp"] = info["cum_bp"][-12:]

        text = (
            f"{name}: 有效成交{total}笔，全天B{full_day_bp}%，"
            f"净额{data['net']/10000:+.0f}万，撤单{data['cancel_total']}笔"
        )
        if rolling_bp is not None:
            text += f"，近30分钟B{rolling_bp}%"
        if close is not None:
            text += f"，现价{close:.2f}"
            if pct is not None:
                text += f"({pct:+.1f}%)"
        print(f"  {text}")
    return alarms


def check_all_positions():
    """Heartbeat-compatible single-cycle check with in-process state retention."""
    global _single_cycle_holdings, _single_cycle_date
    today = datetime.now().date()
    if _single_cycle_date != today:
        _single_cycle_holdings = load_holdings()
        _single_cycle_date = today
    else:
        _single_cycle_holdings = refresh_holdings(_single_cycle_holdings)
    alarms = check(None, _single_cycle_holdings)
    if alarms:
        push_alarm("🚨 持仓告警\n" + "\n".join(alarms))
    return alarms


def _run_main_loop() -> int:
    print(f"持仓监控 v1.4 ({datetime.now():%Y-%m-%d})")
    holdings: dict[str, dict] = {}
    holdings_date = None
    while True:
        now = datetime.now()
        hhmm = now.hour * 100 + now.minute
        if hhmm < 930:
            time.sleep(30)
            continue
        if 1130 <= hhmm < 1300:
            time.sleep(30)
            continue
        if hhmm >= 1505:
            return 0
        if not is_trading_day(now.date()):
            time.sleep(30)
            continue

        current_date = now.date()
        if holdings_date != current_date:
            holdings = load_holdings()
            holdings_date = current_date
            print(f"  {current_date} 已加载{len(holdings)}只持仓")
        else:
            holdings = refresh_holdings(holdings)

        alarms = check(None, holdings)
        if alarms:
            print(f"\n*** {now:%H:%M:%S} 告警:")
            for alarm in alarms:
                print(f"  {alarm}")
            push_alarm("🚨 持仓告警\n" + "\n".join(alarms))
        time.sleep(INTERVAL)


def main() -> int:
    guard = SingleInstance()
    try:
        guard.acquire()
    except AlreadyRunning:
        logger.info("position monitor already running; duplicate launch ignored")
        return 0
    try:
        return _run_main_loop()
    finally:
        guard.release()


if __name__ == "__main__":
    raise SystemExit(main())
