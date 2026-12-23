"""历史分析模块的本地策略表。导入时不读取用户配置，不提供默认持仓或策略。"""

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StockConfig:
    name: str
    sector: str
    stop_loss: float
    take_profit: float
    position_ratio: float
    concept_keywords: tuple[str, ...] = ()
    notes: str = ""


def load_strategy_table(path: str | Path | None = None) -> dict[str, StockConfig]:
    if path is None:
        path = os.getenv("ASHARE_STOCK_STRATEGIES")
    if not path:
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("策略表必须是以证券代码为键的 JSON 对象")
    table = {}
    for code, row in data.items():
        if not code.strip() or not isinstance(row, dict):
            raise ValueError("策略表需要非空代码和对应的配置对象")
        for key in ("name", "sector"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError(f"{code} 的 {key} 必须是非空文本")
        for key in ("stop_loss", "take_profit", "position_ratio"):
            value = row.get(key)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"{code} 的 {key} 必须是有限数值")
        if not 0 <= row["position_ratio"] <= 1:
            raise ValueError(f"{code} 的 position_ratio 必须在 0 到 1 之间")
        keywords = row.get("concept_keywords", [])
        if not isinstance(keywords, list) or not all(isinstance(k, str) and k.strip() for k in keywords):
            raise ValueError(f"{code} 的 concept_keywords 必须是非空文本组成的数组")
        if not isinstance(row.get("notes", ""), str):
            raise ValueError(f"{code} 的 notes 必须是文本")
        table[code] = StockConfig(
            name=row["name"], sector=row["sector"], stop_loss=row["stop_loss"],
            take_profit=row["take_profit"], position_ratio=row["position_ratio"],
            concept_keywords=tuple(keywords), notes=row.get("notes", ""),
        )
    return table


def get_stock_config(code: str) -> StockConfig:
    table = load_strategy_table()
    if code not in table:
        raise KeyError(f"未配置 {code}，请核对 ASHARE_STOCK_STRATEGIES 指向的本地策略表")
    return table[code]
