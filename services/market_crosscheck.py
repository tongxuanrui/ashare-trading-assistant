"""Nightly CH/Tushare cross-source validation entry point."""
from __future__ import annotations

import json

from core.market_crosscheck import run_crosscheck


def main() -> int:
    result = run_crosscheck()
    print(json.dumps(result,ensure_ascii=False,default=str))
    return 0 if result["status"] in {"PASSED","PENDING_FEATURES"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
