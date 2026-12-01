#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate the 11:25 midday briefing from live quotes.

Daily bars are deliberately not used for intraday prices.
"""
from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core.l2_pg import fetchall_dict
from core.tushare_proxy import get_proxy


LOG_PATH = ROOT / "logs" / "midday_service.log"
OUTPUT_PATH = ROOT / "memory" / "midday_briefing.txt"
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler(LOG_PATH, encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
LOGGER = logging.getLogger("midday.service")


def bare(value: object) -> str:
    return str(value or "").split(".")[0]


def normalized(code: str) -> str:
    return code + (".SH" if code.startswith("6") else ".SZ")


def pool_rows() -> list[dict]:
    return fetchall_dict(
        """
        SELECT p.code,COALESCE(NULLIF(l.name,''),NULLIF(w.name,''),p.code) name
        FROM mqtt_subscription_pool p
        LEFT JOIN pool_locked_codes l ON l.code=p.code AND l.enabled
        LEFT JOIN watchlist w
          ON split_part(w.code,'.',1)=p.code AND w.is_active
        ORDER BY p.position
        """
    )


def live_quotes(codes: list[str]) -> dict[str, dict]:
    proxy = get_proxy()
    output: dict[str, dict] = {}
    for start in range(0, len(codes), 20):
        batch = [normalized(code) for code in codes[start : start + 20]]
        frame = proxy.rt_k(ts_code=",".join(batch))
        if frame is None or frame.empty:
            continue
        for row in frame.to_dict("records"):
            code = bare(row.get("ts_code"))
            try:
                close = float(row.get("close") or 0)
                pre_close = float(row.get("pre_close") or 0)
                high = float(row.get("high") or 0)
                low = float(row.get("low") or 0)
            except (TypeError, ValueError):
                continue
            if close > 0 and pre_close > 0:
                output[code] = {
                    "price": close,
                    "change": (close / pre_close - 1) * 100,
                    "high": high,
                    "low": low,
                }
    return output


class MiddayBriefingService:
    def generate_briefing(self) -> str:
        rows = pool_rows()
        names = {row["code"]: row["name"] for row in rows}
        quotes = live_quotes([row["code"] for row in rows])
        performances = [
            {"code": code, "name": names.get(code, code), **quote}
            for code, quote in quotes.items()
        ]
        performances.sort(key=lambda item: item["change"], reverse=True)

        lines = [
            f"📊 {datetime.now():%Y-%m-%d} 午间简报",
            "=" * 50,
            f"订阅池实时行情覆盖: {len(performances)}/{len(rows)}",
            "",
            "【涨幅前三】",
        ]
        lines.extend(
            f"  {item['name']}({item['code']}): {item['change']:+.2f}%"
            for item in performances[:3]
        )
        lines.append("")
        lines.append("【跌幅前三】")
        lines.extend(
            f"  {item['name']}({item['code']}): {item['change']:+.2f}%"
            for item in performances[-3:]
        )
        alerts = [item for item in performances if abs(item["change"]) > 5]
        lines.extend(["", "【异动提醒】"])
        if alerts:
            lines.extend(
                f"  {item['name']}: {'上涨' if item['change'] > 0 else '下跌'} "
                f"{abs(item['change']):.2f}%"
                for item in alerts
            )
        else:
            lines.append("  上午无超过5%的极端波动")
        lines.extend(["", "⚠️ 本简报使用 rt_k 实时价，不以 daily 冒充盘中行情。"])
        return "\n".join(lines)

    def run(self) -> None:
        LOGGER.info("midday briefing service started")
        content = self.generate_briefing()
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT_PATH.write_text(content, encoding="utf-8")
        LOGGER.info("midday briefing saved to %s", OUTPUT_PATH)


if __name__ == "__main__":
    MiddayBriefingService().run()
