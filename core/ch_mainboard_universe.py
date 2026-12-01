# -*- coding: utf-8 -*-
"""沪深主板证券全集。

只负责证券身份和可用历史长度过滤；不包含选股结论，也不修改v5.2/v6.2。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Iterable, List, Mapping, Optional


SH_PREFIXES = ("600", "601", "603", "605")
SZ_PREFIXES = ("000", "001", "002", "003")
ALLOWED_PREFIXES = SH_PREFIXES + SZ_PREFIXES
_BARE_RE = re.compile(r"^\d{6}$")
_RISK_NAME_RE = re.compile(r"(?:\*?ST|PT|退)", re.IGNORECASE)


@dataclass(frozen=True)
class MainboardStock:
    code: str
    ts_code: str
    ch_code: str
    name: str
    exchange: str
    market: str
    list_date: str

    def to_dict(self) -> dict:
        return asdict(self)


def bare_code(value: object) -> str:
    raw = str(value or "").strip().upper()
    raw = raw.replace(".XSHG", "").replace(".XSHE", "")
    raw = raw.replace(".SH", "").replace(".SZ", "")
    return raw


def is_allowed_mainboard_code(value: object) -> bool:
    code = bare_code(value)
    return bool(_BARE_RE.fullmatch(code)) and code.startswith(ALLOWED_PREFIXES)


def expected_exchange(code: str) -> str:
    code = bare_code(code)
    if code.startswith(SH_PREFIXES):
        return "SSE"
    if code.startswith(SZ_PREFIXES):
        return "SZSE"
    return ""


def to_ts_code(code: str) -> str:
    code = bare_code(code)
    exchange = expected_exchange(code)
    if not exchange:
        raise ValueError(f"not an allowed Shanghai/Shenzhen mainboard code: {code}")
    return code + (".SH" if exchange == "SSE" else ".SZ")


def to_ch_code(code: str) -> str:
    code = bare_code(code)
    exchange = expected_exchange(code)
    if not exchange:
        raise ValueError(f"not an allowed Shanghai/Shenzhen mainboard code: {code}")
    # share.flow keeps the exchange suffix.  Tick tables use bare codes and
    # normalize separately in fetch_tick_day().
    return code + (".XSHG" if exchange == "SSE" else ".XSHE")


def _parse_list_date(value: object) -> Optional[date]:
    if isinstance(value,datetime):
        return value.date()
    if isinstance(value,date):
        return value
    # pandas Timestamp等对象优先走日期转换。
    try:
        converted=value.to_pydatetime()
        if isinstance(converted,datetime): return converted.date()
    except (AttributeError,TypeError,ValueError):
        pass
    raw = str(value or "").strip()[:10].replace("-", "")
    if len(raw) != 8 or not raw.isdigit():
        return None
    try:
        return datetime.strptime(raw, "%Y%m%d").date()
    except ValueError:
        return None


def validate_stock_row(
    row: Mapping[str, object],
    as_of: date,
    min_listing_calendar_days: int = 90,
) -> Optional[MainboardStock]:
    code = bare_code(row.get("symbol") or row.get("code") or row.get("ts_code"))
    if not is_allowed_mainboard_code(code):
        return None
    exchange = str(row.get("exchange") or "").upper()
    if exchange and exchange != expected_exchange(code):
        return None
    list_status = str(row.get("list_status") or "L").upper()
    if list_status != "L":
        return None
    name = str(row.get("name") or "").strip()
    if not name or _RISK_NAME_RE.search(name):
        return None
    market = str(row.get("market") or "主板").strip()
    if market and "主板" not in market:
        return None
    listed = _parse_list_date(row.get("list_date"))
    if listed is None or (as_of - listed).days < max(0, int(min_listing_calendar_days)):
        return None
    return MainboardStock(
        code=code,
        ts_code=to_ts_code(code),
        ch_code=to_ch_code(code),
        name=name,
        exchange=expected_exchange(code),
        market="主板",
        list_date=listed.strftime("%Y%m%d"),
    )


def filter_mainboard_rows(
    rows: Iterable[Mapping[str, object]],
    as_of: date,
    min_listing_calendar_days: int = 90,
) -> List[MainboardStock]:
    by_code = {}
    for row in rows:
        stock = validate_stock_row(row, as_of, min_listing_calendar_days)
        if stock is not None:
            by_code[stock.code] = stock
    return [by_code[code] for code in sorted(by_code)]


def fetch_mainboard_universe(as_of: date, min_listing_calendar_days: int = 90) -> List[MainboardStock]:
    """从现有Tushare代理获取权威证券主数据，一次全量调用。"""
    from core.tushare_proxy import get_proxy

    fields = "ts_code,symbol,name,market,exchange,list_status,list_date"
    frame = get_proxy().stock_basic(exchange="", list_status="L", fields=fields)
    if frame is None or frame.empty:
        raise RuntimeError("stock_basic returned no listed securities")
    rows = frame.to_dict("records")
    stocks = filter_mainboard_rows(rows, as_of, min_listing_calendar_days)
    if len(stocks) < 2000:
        raise RuntimeError(f"mainboard security master unexpectedly small: {len(stocks)}")
    return stocks
