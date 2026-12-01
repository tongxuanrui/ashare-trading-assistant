# -*- coding: utf-8 -*-
"""Read-only inventory for point-in-time fine-sector cycle research."""
from __future__ import annotations

import argparse
import json

from core.l2_pg import fetchall_dict


KEYWORDS = [
    "CPU",
    "\u82af\u7247",
    "\u534a\u5bfc\u4f53",
    "\u6709\u8272",
    "\u9ec4\u91d1",
    "\u767d\u9152",
    "\u7a00\u571f",
    "\u7b97\u529b",
    "\u5b58\u50a8",
]


def run() -> dict:
    feature_types = fetchall_dict(
        """SELECT sector_type,source_type,count(*) rows,
                  count(DISTINCT trade_date) trade_days,
                  count(DISTINCT sector_code) sectors,
                  min(trade_date) first_date,max(trade_date) last_date,
                  avg(coverage_ratio) avg_coverage
           FROM sector_l2_daily_features_current
           GROUP BY sector_type,source_type
           ORDER BY sector_type,source_type"""
    )
    membership_types = fetchall_dict(
        """SELECT sector_type,source_type,count(*) rows,
                  count(DISTINCT trade_date) trade_days,
                  count(DISTINCT sector_code) sectors,
                  count(DISTINCT stock_code) stocks,
                  min(trade_date) first_date,max(trade_date) last_date
           FROM sector_stock_membership_daily
           GROUP BY sector_type,source_type
           ORDER BY sector_type,source_type"""
    )
    custom = fetchall_dict(
        """SELECT sector_name,COALESCE(sector_code,'') sector_code,
                  count(DISTINCT stock_code) members,min(mapping_date) first_mapping,
                  max(mapping_date) last_mapping
           FROM sector_stock_map WHERE is_active
           GROUP BY sector_name,sector_code ORDER BY sector_name"""
    )
    keyword_rows = fetchall_dict(
        """SELECT sector_type,sector_code,sector_name,
                  count(DISTINCT trade_date) trade_days,
                  min(trade_date) first_date,max(trade_date) last_date,
                  avg(member_count) avg_members,avg(coverage_ratio) avg_coverage
           FROM sector_l2_daily_features_current
           WHERE sector_name ILIKE ANY(%s)
           GROUP BY sector_type,sector_code,sector_name
           ORDER BY sector_type,sector_name""",
        ([f"%{word}%" for word in KEYWORDS],),
    )
    return {
        "feature_types": feature_types,
        "membership_types": membership_types,
        "custom_sectors": custom,
        "keyword_sectors": keyword_rows,
    }


def summarize(payload: dict) -> dict:
    custom_keywords = []
    for row in payload["custom_sectors"]:
        name = str(row.get("sector_name") or "")
        if any(word.casefold() in name.casefold() for word in KEYWORDS):
            custom_keywords.append(row)
    return {
        "feature_types": payload["feature_types"],
        "membership_types": payload["membership_types"],
        "custom_sector_count": len(payload["custom_sectors"]),
        "custom_keyword_sectors": custom_keywords,
        "feature_keyword_sectors": payload["keyword_sectors"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    payload = run()
    output = payload if args.full else summarize(payload)
    print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
