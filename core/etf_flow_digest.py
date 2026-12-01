# -*- coding: utf-8 -*-
"""三只 ETF 实时资金方向小汇总（510310 / 518880 / 512660）

两个口径并列，冲突时双报：
- 口径A 全市场内外盘（腾讯 quote 外盘/内盘，全量非抽样）→ 方向主依据
- 口径B PG l2_trans 逐笔（抽样，覆盖度随标的差异极大）→ 只作结构参考
大单：单笔成交额 >= 30 万元（仅口径B）
"""
from __future__ import annotations
import io, os, sys, datetime
os.environ.setdefault("NO_PROXY", "*")
os.environ.setdefault("no_proxy", "*")
sys.path.insert(0, r".")
import requests
from core.l2_pg import fetchall_dict

ETF = [("510310", "沪深300ETF"), ("518880", "黄金ETF"), ("512660", "军工ETF国泰")]
BIG = 300000


def in_session() -> bool:
    n = datetime.datetime.now()
    if n.weekday() >= 5:
        return False
    hm = n.hour * 100 + n.minute
    return (930 <= hm <= 1130) or (1300 <= hm <= 1500)


def fetch_quotes() -> dict:
    out = {}
    try:
        q = ",".join("sh" + c for c, _ in ETF) + ",sh000001"
        r = requests.get(f"https://qt.gtimg.cn/q={q}", timeout=8,
                         proxies={"http": None, "https": None})
        for line in r.text.split(";"):
            line = line.strip()
            if not line.startswith("v_sh"):
                continue
            f = line.split('"')[1].split("~")
            code = f[2]
            idx = None
            for i, v in enumerate(f):
                if len(v) == 14 and v.isdigit() and v.startswith("20"):
                    idx = i
                    break
            out[code] = {
                "last": float(f[3]), "pre_close": float(f[4]),
                "vol": float(f[6]), "outer": float(f[7]), "inner": float(f[8]),
                "amount": float(f[37]) * 1e4,
                "high": float(f[idx + 3]) if idx else 0.0,
                "low": float(f[idx + 4]) if idx else 0.0,
                "pct": float(f[idx + 2]) if idx else 0.0,
            }
    except Exception:
        pass
    return out


def main() -> None:
    if not in_session():
        return
    now = datetime.datetime.now()
    quotes = fetch_quotes()
    ipct = quotes.get("000001", {}).get("pct")

    cut = now - datetime.timedelta(minutes=30)
    if now.hour == 13 and now.minute < 30:
        cut = now.replace(hour=13, minute=0, second=0, microsecond=0)
    cut_s = cut.strftime("%H%M%S") + "000"

    buf = io.StringIO()
    buf.write(f"📊 ETF资金方向 {now:%H:%M}"
              + (f"｜上证 {ipct:+.2f}%" if ipct is not None else "") + "\n")

    recs, notes, conflicts = [], [], []
    for code, name in ETF:
        q = quotes.get(code)
        snap = fetchall_dict(
            "select pre_close,last_price,volume,turnover from l2_snapshot "
            "where code=%s and trade_date=CURRENT_DATE "
            "order by snapshot_time desc limit 1", (code,))
        if not snap or not q:
            buf.write(f"⚪ {name} {code} 无行情\n")
            continue
        s = snap[0]
        last = q["last"]; pct = q["pct"]
        vol = float(s["volume"]) or 0; to = float(s["turnover"]) or 0
        vwap = to / vol if vol else 0
        vdev = (last / vwap - 1) * 100 if vwap else 0

        # 口径A 全市场内外盘
        ov, iv = q["outer"], q["inner"]
        a_bsh = ov / (ov + iv) * 100 if (ov + iv) else 0
        a_net = (ov - iv) / (ov + iv) * q["amount"] if (ov + iv) else 0

        # 口径B 抽样逐笔
        rows = fetchall_dict(
            "select trade_amount,bs_flag,trade_time from l2_trans "
            "where code=%s and trade_date=CURRENT_DATE and bs_flag in ('B','S')", (code,))
        tb = sum(float(x["trade_amount"]) for x in rows if x["bs_flag"] == "B")
        ts = sum(float(x["trade_amount"]) for x in rows if x["bs_flag"] == "S")
        tall = tb + ts
        b_bsh = tb / tall * 100 if tall else 0
        cover = tall / to * 100 if to else 0

        big = [x for x in rows if float(x["trade_amount"]) >= BIG]
        gb = sum(float(x["trade_amount"]) for x in big if x["bs_flag"] == "B")
        gs = sum(float(x["trade_amount"]) for x in big if x["bs_flag"] == "S")
        gnet = gb - gs

        recent = [x for x in rows if str(x["trade_time"]).zfill(9) >= cut_s]
        rb = sum(float(x["trade_amount"]) for x in recent if x["bs_flag"] == "B")
        rs = sum(float(x["trade_amount"]) for x in recent if x["bs_flag"] == "S")
        rnet = rb - rs

        arrow = "🟢" if a_net > 0 else ("🔴" if a_net < 0 else "⚪")
        buf.write(f"{arrow} {name} {code}  {last:.3f}（{pct:+.2f}%）"
                  f"{'站上' if vwap and last >= vwap else '跌破'}VWAP {vdev:+.2f}%\n")
        buf.write(f"   全市场主动 {a_net/1e4:+.0f}万（买占{a_bsh:.0f}%）")
        if tall:
            buf.write(f"｜抽样逐笔 B占{b_bsh:.0f}%（覆盖{cover:.0f}%）")
            if big:
                buf.write(f"｜大单{gnet/1e4:+.0f}万（{len(big)}笔）")
            else:
                buf.write("｜无≥30万大单")
            buf.write(f"｜近30分{rnet/1e4:+.0f}万\n")
        else:
            buf.write("｜逐笔未接入\n")

        if tall and ((a_net > 0) != (tb - ts > 0)) and abs(a_net) > 300e4:
            conflicts.append(name)
        if cover < 5:
            notes.append(f"{name}逐笔覆盖{cover:.0f}%")
        recs.append((name, a_net, a_bsh))

    if recs:
        buf.write("\n")
        best = max(recs, key=lambda x: x[2])
        worst = min(recs, key=lambda x: x[2])
        buf.write(f"→ 全市场主动买占比最高：{best[0]}（{best[2]:.0f}%，{best[1]/1e4:+.0f}万）\n")
        buf.write(f"→ 最低：{worst[0]}（{worst[2]:.0f}%，{worst[1]/1e4:+.0f}万）\n")
        if conflicts:
            buf.write("⚠️ 两口径方向相反：" + "、".join(conflicts) + "（以全市场内外盘为准）\n")
        if notes:
            buf.write("ℹ️ " + "；".join(notes) + "\n")

    text = buf.getvalue().rstrip()
    if text:
        out_path = None
        if "--out" in sys.argv:
            i = sys.argv.index("--out")
            if i + 1 < len(sys.argv):
                out_path = sys.argv[i + 1]
        if out_path:
            with open(out_path, "w", encoding="utf-8") as fh:
                fh.write(text + "\n")
        else:
            print(text)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"ETF汇总异常: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
