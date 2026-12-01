# -*- coding: utf-8 -*-
"""持仓(国投资本/黄金ETF)价格接近止损或止盈线预警。

2026-10-16 更新：招商证券/中银证券/日盈电子已全部清仓（主人确认），移出监控；
现持 国投资本 600061 + 518880 黄金ETF。

用法: python services/holdings_price_alert.py
输出:
  STATUS 行（每次运行都给，供参考）
  仅在“新触发”阈值时输出 ALERT 行（带30分钟冷却，状态存 state/price_alert_state.json）
退出码始终 0（避免 cron 误报失败）。
"""
from __future__ import annotations

import json
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STATE = ROOT / "state" / "price_alert_state.json"
COOLDOWN_MIN = 30

# code: (名称, 昨收, [ (阈值, 方向, 级别, 说明), ... ])
# 方向 'down' = 跌破该价触发; 'up' = 涨过该价触发
WATCH = {
    "600061.SH": ("国投资本", [
        (6.12, "down", "WARN", "接近止损6.07（年内低）"),
        (6.07, "down", "STOP", "破年内低6.07→抗跌失效，减半或清仓"),
        (6.45, "up", "SELL", "第一档止盈6.45-6.50→卖4成"),
        (6.58, "up", "SELL", "第二档止盈6.58-6.66→卖4成"),
    ]),
    "518880.SH": ("黄金ETF", [
        (8.15, "down", "STOP", "破止损8.15→清仓（另看伦敦金是否失守4066）"),
        (8.75, "up", "SELL", "站上8.75→激活止盈，转移动止盈"),
    ]),
}


def _fetch_price(pro, ts_code: str):
    """优先 rt_k（股票）；ETF 等 rt_k 不支持的品种回退到新浪实时行情。

    返回 (name, px, pre_close, high, low) 或 None。
    """
    try:
        r = pro.query("rt_k", ts_code=ts_code)
        recs = r.to_dict("records")
        if recs:
            d = recs[0]
            px = float(d.get("close") or 0)
            pc = float(d.get("pre_close") or 0)
            if px:
                return (ts_code, px, pc, d.get("high"), d.get("low"))
    except Exception:
        pass
    # 回退：新浪实时（支持 ETF）
    code, mkt = ts_code.split(".")
    sym = ("sh" if mkt.upper() == "SH" else "sz") + code
    req = urllib.request.Request(
        "https://hq.sinajs.cn/list=" + sym,
        headers={"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"},
    )
    raw = urllib.request.urlopen(req, timeout=8).read().decode("gbk", "ignore")
    parts = raw.split('"')[1].split(",")
    px = float(parts[3])
    pc = float(parts[2])
    if not px:
        return None
    return (ts_code, px, pc, parts[4], parts[5])


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(s: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    from core.tushare_proxy import get_proxy

    now = datetime.now()
    p = get_proxy()
    state = load_state()
    alerts = []
    for ts_code, (name, rules) in WATCH.items():
        try:
            got = _fetch_price(p, ts_code)
            if not got:
                print(f"STATUS {name} {ts_code} 无实时价(未开盘或数据缺失)")
                continue
            _, px, pc, high, low = got
            pct = (px / pc - 1) * 100 if pc else 0.0
            print(f"STATUS {name} {ts_code} 现价{px:.2f} ({pct:+.2f}%) 昨收{pc:.2f} 高{high} 低{low}")
            for thr, direction, level, note in rules:
                hit = (px <= thr) if direction == "down" else (px >= thr)
                if not hit:
                    continue
                key = f"{ts_code}:{level}:{thr}"
                last = state.get(key)
                if last:
                    try:
                        gap = (now - datetime.fromisoformat(last)).total_seconds() / 60
                        if gap < COOLDOWN_MIN:
                            continue
                    except Exception:
                        pass
                state[key] = now.isoformat(timespec="seconds")
                alerts.append(f"ALERT {level} {name} {ts_code} 现价{px:.2f} ({pct:+.2f}%) 触发{thr} → {note}")
        except Exception as exc:  # noqa: BLE001
            print(f"STATUS {name} {ts_code} 取价失败: {exc}")

    save_state(state)
    for line in alerts:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
