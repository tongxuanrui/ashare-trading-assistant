"""Build one read-only stock review from a close-of-day research snapshot."""

from datetime import date
from decimal import Decimal
import math
import re

from .market_context import market_context
from .selection import evaluate_selection
from .signal_review import review_signals


def _number(value, field, *, minimum=-1e16, maximum=1e16, integer=False, money=False):
    if (type(value) not in (int, float) or not minimum <= value <= maximum
            or not math.isfinite(value) or (integer and not isinstance(value, int))):
        raise ValueError(f"{field} 数值无效，请核对单位和范围")
    if money:
        if abs(value) >= 2**46:  # Above this amount floats cannot distinguish adjacent cents.
            raise ValueError(f"{field} 金额过大，无法精确到分")
        if Decimal(str(value)) * 100 % 1:
            raise ValueError(f"{field} 金额请按元填写，最多两位小数")
    return value


def _date(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError(f"{field} 请填写 YYYY-MM-DD")
    return date.fromisoformat(value)


def _check_source(snapshot, row, field, *keys):
    """A joined data feed may carry its own identity. Never silently overwrite it."""
    for key in keys:
        if key in row and row[key] != snapshot[key]:
            raise ValueError(f"{field}.{key} 与个股快照不一致")
    if "synthetic" in row and row["synthetic"] is not snapshot["synthetic"]:
        raise ValueError(f"{field}.synthetic 需与快照一致，不能混用真实与虚构数据")


def _validate(snapshot):
    if not isinstance(snapshot, dict):
        raise ValueError("请提供一份个股快照")
    for key, size in (("code", 6), ("name", 60), ("version", 60)):
        text = snapshot.get(key)
        if (not isinstance(text, str) or not text.strip() or len(text) > size
                or text != text.strip() or not text.isprintable()):
            raise ValueError(f"请核对 {key}")
    if not re.fullmatch("[0-9]{6}", snapshot["code"]):
        raise ValueError("code 请按六位数字字符串填写")
    if type(snapshot.get("synthetic")) is not bool:
        raise ValueError("请用 synthetic 指明是否为虚构样本")
    cutoff = _date(snapshot.get("date"), "date")
    if cutoff.weekday() >= 5:
        raise ValueError("date 不能是周末")
    _number(snapshot.get("close"), "close", minimum=1e-6, maximum=1e9)
    _number(snapshot.get("ma20"), "ma20", minimum=1e-6, maximum=1e9)
    _number(snapshot.get("change_pct"), "change_pct", minimum=-100, maximum=1e5)
    rows = snapshot.get("history")
    if not isinstance(rows, list) or len(rows) > 3:
        raise ValueError("history 只接收最近三个交易日，缺少记录时请传空列表或已有的末尾几日")
    days = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("history 需要逐日记录")
        _check_source(snapshot, row, "history", "code", "version")
        day = _date(row.get("date"), "history.date")
        if day.weekday() >= 5:
            raise ValueError("history.date 不能是周末")
        days.append(day)
        if row.get("score") is not None:
            _number(row["score"], "score", minimum=0, maximum=100)
        for key in ("daily_net", "large_net"):
            if row.get(key) is not None:
                _number(row[key], key, money=True)
    if days and (days != sorted(set(days)) or days[-1] != cutoff):
        raise ValueError("history 需按交易日升序、不可重复，且截至报告日")
    sessions = snapshot.get("sessions")
    if sessions is not None:
        if not isinstance(sessions, list) or len(sessions) != 3:
            raise ValueError("sessions 需提供截至报告日的三个交易日")
        calendar = [_date(day, "sessions") for day in sessions]
        if (calendar != sorted(set(calendar)) or calendar[-1] != cutoff
                or any(day.weekday() >= 5 for day in calendar)
                or (days and calendar[-len(days):] != days)):
            raise ValueError("history 与 sessions 的交易日不一致")
    elif any((end - start).days != (3 if start.weekday() == 4 else 1)
             for start, end in zip(days, days[1:])):
        raise ValueError("history 有工作日间隔，如遇休市请用 sessions 确认最近三个交易日")
    market = snapshot.get("market")
    if market is not None:
        if not isinstance(market, dict) or market.get("date") != snapshot["date"]:
            raise ValueError("market.date 需与报告日一致")
        _check_source(snapshot, market, "market")
        for key in ("market_breadth", "index_sh"):
            if key in market and not isinstance(market[key], dict):
                raise ValueError(f"market.{key} 必须是对象")
            if key in market:
                _check_source(snapshot, market[key], f"market.{key}", "date")


def _amount(value):
    if abs(value) >= 10_000 and value % 100 == 0:
        return f"{value / 10_000:+,.2f} 万元"
    return f"{value:+,.2f} 元" if value else "0 元"


_QUALITY = {
    "l2_stale": "逐笔快照已过期", "l2_thin": "有效成交笔数不足",
    "direction_evidence_missing": "缺少方向核对依据",
    "bs_order_direction_mismatch": "成交方向与委托顺序冲突",
}
_FLOW = {
    "chasing": "当日涨幅超过 5%",
    "full_day_buy_ratio": "开盘以来主动买入金额占比低于 52%",
    "full_day_big_order": "大单净额未转正",
}


def _possible_large_net(buy, sell, large_net):
    """Million-yuan trades are a subset of the supplied 300k+ trades."""
    def intervals(total):
        yield 0, 0
        if total >= 1_000_000:
            yield total, total
        # If the two tiers differ, at least one 300k–1m trade remains.
        if total >= 1_300_000:
            yield 1_000_000, total - 300_000

    return any(lo_buy - hi_sell <= large_net <= hi_buy - lo_sell
               for lo_buy, hi_buy in intervals(buy)
               for lo_sell, hi_sell in intervals(sell))


def _flows(snapshot):
    from core.core_pool_opportunity_monitor import evaluate_intraday_gate
    from core.force_analyzer import analyze_main_force_behavior
    from core.heuristic_engine.engine import evaluate

    data = snapshot.get("intraday")
    missing = {"status": "insufficient", "facts": [], "flags": [], "missing": []}
    if data is None:
        return {**missing, "missing": ["未提供收盘时的逐笔汇总。"]}
    if not isinstance(data, dict) or data.get("date") != snapshot["date"]:
        raise ValueError("intraday.date 需与报告日一致")
    _check_source(snapshot, data, "intraday", "code")
    if data.get("window_scope") != "full_session_cumulative":
        return {**missing, "missing": ["需要开盘以来的累计成交，不能用短时快照代替。"]}

    counts = ("trans_count", "direction_valid_count", "direction_mismatch_count")
    amounts = ("buy_amount", "sell_amount", "big_buy", "big_sell")
    windows = ("net_prev_5m", "net_5m")
    absent = [k for k in (*counts, *amounts, *windows, "age_seconds") if data.get(k) is None]
    if absent:
        return {**missing, "missing": ["缺少逐笔字段 " + "、".join(absent)]}
    for key in counts:
        _number(data[key], key, minimum=0, integer=True)
    _number(data["age_seconds"], "age_seconds", minimum=0)
    for key in (*amounts, *windows):
        _number(data[key], key, minimum=0 if key in amounts else -1e16, money=True)
    if any(data[key] > data["trans_count"] for key in counts[1:]):
        raise ValueError("逐笔方向核对笔数不能超过总笔数")
    if data["direction_mismatch_count"] > data["direction_valid_count"]:
        raise ValueError("方向冲突笔数不能超过已核对方向的笔数")
    if data["big_buy"] > data["buy_amount"] or data["big_sell"] > data["sell_amount"]:
        raise ValueError("大单金额不能超过同方向的累计成交额")
    if any(0 < data[key] < 300_000 for key in ("big_buy", "big_sell")):
        raise ValueError("单笔至少 30 万元，大单累计额不能介于 0 和 30 万元之间")
    money = {k: Decimal(str(data[k])) for k in (*amounts, *windows)}
    for sign, key in ((1, "buy_amount"), (-1, "sell_amount")):
        if sum(max(0, sign * money[k]) for k in windows) > money[key]:
            raise ValueError("两个时间段的净额与当日累计成交额矛盾")
    if data["buy_amount"] + data["sell_amount"] <= 0:
        return {**missing, "missing": ["缺少有效的成交金额。"]}
    metrics, failures = evaluate_intraday_gate(
        l2=data, pct=snapshot["change_pct"], age_seconds=data["age_seconds"],
    )
    errors = [_QUALITY[k] for k in failures if k in _QUALITY]
    if errors:
        return {**missing, "missing": errors}
    large = snapshot["history"][-1].get("large_net") if snapshot["history"] else None
    if large is not None and not _possible_large_net(money["big_buy"], money["big_sell"], Decimal(str(large))):
        raise ValueError("同日百万大单净额与 30 万元以上大单的买卖额矛盾，请核对单位和数据源")
    flags = [_FLOW[k] for k in failures if k in _FLOW]
    daily_net = money["buy_amount"] - money["sell_amount"]
    big_net = money["big_buy"] - money["big_sell"]
    net, big, rest = float(daily_net), float(big_net), float(daily_net - big_net)
    total = float(money["net_prev_5m"] + money["net_5m"])
    if "five_minute_confirmation" in failures:
        if total < 0:
            flags.append(f"收盘前 10 分钟合计 {_amount(total)}，买盘未完全抵消卖压。")
        elif total == 0:
            flags.append("收盘前 10 分钟买卖相抵，合计净额为零。")
        else:
            flags.append(f"最后 5 分钟净额 {_amount(metrics['net_5m'])}，买盘转弱。")
    label = analyze_main_force_behavior(
        {"net_amt": net, "big_net_amt": big, "window_scope": data["window_scope"]},
        price_chg=snapshot["change_pct"],
    )["behavior"]
    facts = [
        f"全天主动买入占 {metrics['buy_ratio']:.1%}，净额 {_amount(net)}。"
        f"单笔 30 万元及以上净额 {_amount(big)}，其余 {_amount(rest)}。",
        f"前 5 分钟 {_amount(metrics['net_prev_5m'])}，后 5 分钟 {_amount(metrics['net_5m'])}，"
        f"两段合计 {_amount(total)}。短时检查要求后段和合计都为正。",
    ]
    gaps = []
    if data.get("order_ratio") is not None and data["sell_amount"] > 0:
        # Match the two-decimal ratios supplied by the live context builder.
        orders = round(_number(data["order_ratio"], "order_ratio", minimum=0), 2)
        trades = round(data["buy_amount"] / data["sell_amount"], 2)
        verdict = evaluate(
            {"direction": "buy", "l2_order_ratio": orders, "l2_trans_ratio": trades},
            observe_only=True,
        )
        facts.append(f"累计买卖委托量比 {orders:.2f}，主动买卖成交金额比 {trades:.2f}。")
        if "R-K10" in verdict["vetoed_by"]:
            flags.append("买入委托偏多，但实际成交偏卖（R-K10）")
    else:
        gaps.append("缺少委托量比或卖出金额为零，跳过委托背离检查。")
    return {
        "status": "review" if flags else "checked", "label": label,
        "net": net, "large_net": big, "rest_net": rest, "net_10m": total, **metrics,
        "facts": facts, "flags": flags, "missing": gaps,
    }


def _price_volume(snapshot):
    """Run the existing price/flow rules independently of intraday feed quality."""
    from core.five_dimension import calculate_five_dimension_score

    data = snapshot.get("price_volume")
    if data is None:
        return {"status": "insufficient", "facts": [], "flags": [],
                "missing": ["未提供量比和独立资金流，跳过价量背离检查。"]}
    if not isinstance(data, dict) or data.get("date") != snapshot["date"]:
        raise ValueError("price_volume.date 需与报告日一致")
    _check_source(snapshot, data, "price_volume", "code")
    amount, ratio = data.get("net_mf"), data.get("vol_ratio")
    if amount is not None:
        _number(amount, "net_mf", money=True)
    if ratio is not None:
        _number(ratio, "vol_ratio", minimum=0)
    if amount is None or ratio is None:
        return {"status": "insufficient", "facts": [], "flags": [],
                "missing": ["缺少量比或独立资金流，跳过价量背离检查。"]}
    if amount == 0:
        return {"status": "insufficient", "facts": [], "flags": [],
                "missing": ["独立资金流为零，原规则未执行价量背离检查。"]}
    lines = calculate_five_dimension_score(
        price=Decimal(str(snapshot["close"])), ma20=Decimal(str(snapshot["ma20"])),
        net_mf=amount / 10_000, vol_ratio=ratio,
    )["details"]["technical"]
    # Price vs MA20 is independent of today's direction.
    names = {"诱多警告": "诱多警告", "疑似吸筹": "疑似吸筹",
             "高位缩量拉涨": "高位缩量（高于 20 日均线超过 8%，量比低于 0.5）"}
    signals = [label for tag, label in names.items() if any(line.startswith(tag) for line in lines)]
    flags = [tag for tag in signals if tag != "疑似吸筹"]
    detail = "、".join(signals) or "未触发价量背离提示"
    return {"status": "review" if flags else "checked", "flags": flags, "missing": [],
            "facts": [f"量比 {ratio:g}，独立资金流 {_amount(amount)}。{detail}。"]}


def build_stock_report(snapshot: dict) -> dict:
    """Keep eligibility, observed flows, prior outcomes and market context separate."""
    _validate(snapshot)
    selection = evaluate_selection(snapshot)
    selection["dates"] = [r["date"] for r in snapshot["history"]]
    flow = _flows(snapshot)
    price_volume = _price_volume(snapshot)
    market = market_context(snapshot.get("market"))
    history = review_signals(snapshot)
    # A signal inside the last three sessions cannot have a T+3 result yet,
    # even if a holiday gap made it appear old enough by weekday count.
    if snapshot.get("sessions") and history["rows"] and history["rows"][0]["signal_date"] >= snapshot["sessions"][0]:
        raise ValueError("previous_signals 的第三日结果与 sessions 矛盾，信号后尚不足三个交易日")
    reasons = [*history["reasons"], *flow["flags"], *price_volume["flags"]]
    gaps = [*flow["missing"], *price_volume["missing"]]
    if market["status"] == "insufficient":
        gaps.append(market["reason"])
    if selection["status"] == "insufficient":
        gaps.insert(0, selection["reason"])
    if history["total"] < 10:
        gaps.append("同股同版本可比样本不足 10 条，不启用滚动比例提醒。")
    if reasons:
        priority = "优先复核"
    elif gaps:
        priority = "证据待补"
    else:
        priority = "常规跟踪"
    return {
        "schema": "stock-review-v1",
        "stock": {k: snapshot[k] for k in ("code", "name", "date", "version", "synthetic",
                                          "close", "change_pct", "ma20")},
        "selection": selection, "flow": flow, "price_volume": price_volume,
        "history": history, "market": market,
        "review": {"priority": priority, "reasons": reasons, "missing": gaps},
    }
