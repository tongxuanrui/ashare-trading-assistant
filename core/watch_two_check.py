# -*- coding: utf-8 -*-
"""持仓预警 单次检查（cron 驱动，只在触线时输出；否则静默）。

监控对象 = PG current_holdings 中 shares>0 的实际持仓，线位在此表维护：

  510310 沪深300ETF  成本 4.058  关键位 3.917（收盘破→次日减半）  止损 3.860
  600343 航天动力    成本 16.31  关键位 15.630（破→计划作废）    止损 15.200  目标一 17.750（减半）
  513010 恒生科技ETF 成本 0.494  关键位 0.488（收盘破→清）       止损 0.470

2026-10-29 重写：
  - 删除 512660（未持仓，旧任务每天三次误报"到买点"）
  - 删除过期的 e_low=4.010 / MA10=4.1202 / MA20=4.2434，改为上面的实际线位
  - 新增 600343、513010
  - 冷却 30 分钟/同一条线，避免刷屏
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("NO_PROXY", "*")
os.environ.setdefault("no_proxy", "*")
sys.path.insert(0, r".")

WORK = Path(r".")
STATE = WORK / "logs" / "watch_two_state.json"

# code -> 线位定义
LEVELS = {
    "510310": {
        "name": "沪深300ETF",
        "cost": 4.058,
        "stop": 3.860,
        "key": 3.917,
        "target": None,
        "stop_text": "距成本 -4.9%，已破 3.917 关键位，清仓不摊薄",
        "key_text": "三重低点（10/20/60日）破了，次日减半 2500 股",
    },
    "600343": {
        "name": "航天动力",
        "cost": 16.310,
        "stop": 15.200,
        "key": 15.630,
        "target": 17.750,
        "stop_text": "止损线，收盘价判定，无条件清仓",
        "key_text": "破前低 15.63，原计划作废，止损 15.20 待命",
    },
    "513010": {
        "name": "恒生科技ETF",
        "cost": 0.494,
        "stop": 0.470,
        "key": 0.488,
        "target": None,
        "stop_text": "止损线，清仓",
        "key_text": "10/20/60日三重低点破了，收盘破则清仓",
    },
    # 2026-10-30 备选建仓线（未持仓时不影响推送，买入并写入 current_holdings 后自动生效）
    "600690": {
        "name": "海尔智家",
        "cost": 19.400,
        "stop": 18.950,
        "key": 19.280,
        "target": 21.050,
        "stop_text": "止损（-2.3%=1.8σ），收盘破则清仓",
        "key_text": "10-27 最低/250日最低收盘区，破了计划作废",
    },
}

COOLDOWN = 30 * 60


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(s: dict) -> None:
    try:
        STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def in_session() -> bool:
    n = datetime.datetime.now()
    if n.weekday() >= 5:
        return False
    hm = n.hour * 100 + n.minute
    return (930 <= hm <= 1130) or (1300 <= hm <= 1500)


def prefix(code: str) -> str:
    return "sh" if code[0] in "56" else "sz"


def parse_quote(raw: str) -> dict:
    f = raw.split("~")
    try:
        return {
            "last": float(f[3]),
            "pre_close": float(f[4]),
            "pct": float(f[32]),
            "high": float(f[33]),
            "low": float(f[34]),
        }
    except Exception:
        return {}


def holdings() -> list[str]:
    try:
        from core.l2_pg import fetchall

        rows = fetchall("select code from current_holdings where shares>0")
        return [r[0] for r in rows]
    except Exception:
        return []


def main() -> None:
    if not in_session():
        return

    codes = [c for c in holdings() if c in LEVELS]
    if not codes:
        return

    import requests

    state = load_state()
    out: list[str] = []

    def fire(key: str, text: str) -> None:
        if time.time() - float(state.get(key, 0)) < COOLDOWN:
            return
        state[key] = time.time()
        save_state(state)
        out.append(text)

    url = "https://qt.gtimg.cn/q=" + ",".join(prefix(c) + c for c in codes)
    quotes: dict[str, dict] = {}
    try:
        r = requests.get(url, timeout=8, proxies={"http": None, "https": None})
        for line in r.text.split(";"):
            line = line.strip()
            if not line.startswith("v_"):
                continue
            body = line.split('"')[1]
            code = body.split("~")[2]
            quotes[code] = parse_quote(body)
    except Exception:
        return

    for code in codes:
        q = quotes.get(code)
        if not q:
            continue
        L = LEVELS[code]
        px, pct = q["last"], q["pct"]
        pl = (px / L["cost"] - 1) * 100
        head = f"{code} {L['name']} 现价 {px:.3f}（{pct:+.2f}%）日高 {q['high']:.3f} 日低 {q['low']:.3f}\n成本 {L['cost']:.3f} → 浮动 {pl:+.2f}%"

        if px <= L["stop"]:
            fire(f"{code}_stop", f"🔴 {head}\n**触及止损 {L['stop']:.3f}** — {L['stop_text']}")
        elif px <= L["key"]:
            fire(f"{code}_key", f"🟠 {head}\n**跌破关键位 {L['key']:.3f}** — {L['key_text']}")
        elif L["target"] and px >= L["target"]:
            fire(
                f"{code}_target",
                f"🟢 {head}\n**触及目标一 {L['target']:.3f}** — 按计划减半落袋，剩余止损上移\n（+{int((L['target'] - L['cost']) * 100)}元/100股，按你的实际股数折算）",
            )

    if out:
        print("\n\n".join(out))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
