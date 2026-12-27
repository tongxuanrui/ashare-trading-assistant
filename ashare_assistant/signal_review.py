"""Read-only, point-in-time review of one stock and one strategy version."""

from datetime import date
from decimal import Decimal
import re


# Match youzi.rules.supervisor without loading its .env or changing stdout
# when somebody imports the offline report. The scope and price window differ.
ROLL_N = 10
WINRATE_FLOOR = 0.55
MAX_CONSEC_LOSS = 2


def check_ts_code(item, code, prefix):
    """A joined quote may only carry a provider symbol instead of a bare code."""
    if "ts_code" not in item:
        return
    symbol = item["ts_code"]
    if not isinstance(symbol, str) or not re.fullmatch(
        code + r"(?:\.(?:SH|SZ|BJ|XSHG|XSHE))?", symbol.strip().upper()
    ):
        raise ValueError(f"{prefix}ts_code 与股票代码 {code} 不一致")


def _identity(item, prefix=""):
    if not isinstance(item, dict):
        raise ValueError(f"{prefix or 'snapshot'} 需要一个对象")
    code, version = item.get("code"), item.get("version")
    if not isinstance(code, str) or not re.fullmatch("[0-9]{6}", code):
        raise ValueError(f"{prefix}code 请按六位数字字符串填写")
    check_ts_code(item, code, prefix)
    if (not isinstance(version, str) or not 1 <= len(version) <= 60
            or version != version.strip() or not version.isprintable()):
        raise ValueError(f"{prefix}version 请填写 1 至 60 个字符的策略版本")
    return code, version


def _day(value, field, *, session=False):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} 请填写有效日期 YYYY-MM-DD") from None
    if day.isoformat() != value:
        raise ValueError(f"{field} 请填写 YYYY-MM-DD")
    if session and day.weekday() >= 5:
        raise ValueError(f"{field} 请填写交易日，不能是周末")
    return day


def recent_sessions(values, cutoff):
    """Parse a source calendar or the three dates attached to an imported screen."""
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError("sessions 需提供截至报告日的三个交易日")
    sessions = [_day(value, "sessions", session=True) for value in values]
    if sessions != sorted(set(sessions)) or values[-1] != cutoff:
        raise ValueError("sessions 应按日期升序、不可重复，且截至报告日")
    return sessions


def _prices(row, prefix):
    prices = []
    for key in ("next_open", "third_close", "period_low"):
        value = row.get(key)
        if value is not None and (type(value) not in (int, float) or not 1e-6 <= value <= 1e9):
            raise ValueError(f"{prefix}{key} 需要有效正数价格")
        prices.append(value)
    opening, close, low = prices
    if low is not None and any(low > p for p in (opening, close) if p is not None):
        raise ValueError(f"{prefix}period_low 不能高于次日开盘价或第三日收盘价")
    if None in prices:
        return None
    return tuple(Decimal(str(p)) for p in prices)


def _third_close_possible(day, known, sessions):
    # Supplied sessions replace weekdays within their range, including holidays.
    count = sum(day < session <= known for session in sessions)
    if count >= 3:
        return True
    # Earlier dates have no calendar. Count at most three potential weekdays.
    stop = known.toordinal() + 1
    if sessions:
        stop = min(stop, sessions[0].toordinal())
    for ordinal in range(day.toordinal() + 1, stop):
        if date.fromordinal(ordinal).weekday() < 5:
            count += 1
            if count == 3:
                return True
    return False


def review_signals(snapshot: dict) -> dict:
    """Compare T+3 close and T+1 to T+3 low with T+1 open, before costs.

    The supplier must use consistently adjusted prices and actual trading
    sessions. Without an exchange calendar we can only reject impossibly
    early results, not verify holidays, suspensions or the supplied prices.
    """
    target = _identity(snapshot)
    cutoff = _day(snapshot.get("date"), "date", session=True)
    calendar = snapshot.get("sessions")
    sessions = recent_sessions(calendar, snapshot["date"]) if calendar is not None else []
    signals = snapshot.get("previous_signals", [])
    if not isinstance(signals, list):
        raise ValueError("previous_signals 需要列表")

    settled = {}
    unavailable = set()
    other = 0
    for i, row in enumerate(signals):
        prefix = f"previous_signals[{i}]."
        identity = _identity(row, prefix)
        day = _day(row.get("signal_date"), prefix + "signal_date", session=True)
        if day >= cutoff:
            continue
        if identity != target:
            other += 1
            continue
        if "synthetic" in row and "synthetic" in snapshot and row["synthetic"] is not snapshot["synthetic"]:
            raise ValueError(f"{prefix}synthetic 与报告不一致，不能混用真实与虚构信号")
        if "known_on" not in row:
            raise ValueError(f"{prefix}known_on 缺失，待到期请填 null")
        known = None if row["known_on"] is None else _day(row["known_on"], prefix + "known_on")
        if known is None or known > cutoff:
            unavailable.add(day)
            continue

        if not _third_close_possible(day, known, sessions):
            detail = "，请核对 sessions" if sessions else ""
            raise ValueError(f"{prefix}known_on 早于信号后第三个交易日{detail}")
        prices = _prices(row, prefix)
        if prices is None:
            unavailable.add(day)
            continue
        result = (known, *prices)
        if day in settled and settled[day] != result:
            raise ValueError(f"{prefix}signal_date 同日存在冲突的已知结果")
        settled[day] = result

    rows = []
    streak = 0
    for day in sorted(settled):
        known, opening, close, low = settled[day]
        streak = 0 if close > opening else streak + 1
        rows.append({
            "signal_date": day.isoformat(), "known_on": known.isoformat(),
            "return_pct": float((close - opening) * 100 / opening),
            "low_pct": float((low - opening) * 100 / opening),
        })

    recent = rows[-ROLL_N:]
    window = len(recent)
    positive = sum(row["return_pct"] > 0 for row in recent)
    reasons = []
    if streak >= MAX_CONSEC_LOSS:
        reasons.append(f"最近连续 {streak} 次信号的第三日收盘价都未超过次日开盘价，持平也计入。")
    if window == ROLL_N and positive / window < WINRATE_FLOOR:
        reasons.append(
            f"最近 {window} 次信号中有 {positive} 次涨幅为正，"
            f"占 {positive / window:.0%}，低于 {WINRATE_FLOOR:.0%} 的复核线。"
        )
    status = "normal" if window == ROLL_N else "limited"
    if reasons:
        status = "review"
    elif not window:
        status = "empty"
    return {
        "status": status, "reasons": reasons,
        "total": len(rows), "other": other, "pending": len(unavailable - settled.keys()),
        "streak": streak, "window": window, "positive": positive, "rows": recent[::-1],
    }
