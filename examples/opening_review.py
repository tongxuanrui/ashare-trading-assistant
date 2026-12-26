"""An offline, fictional session. Keep market context, auction flags and later prices separate."""

import argparse
import json
import math
from pathlib import Path

from youzi.emotion.cycle_dashboard import classify_stage
from youzi.risk_scan import auction_warnings


def price_change(price, reference):
    """Percentage points, rounded like the opening gap in youzi.micro.auction."""
    for value in (price, reference):
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError("价格必须为正的有限数值")
    return round((price / reference - 1) * 100, 2)


def review_open(previous_close, opening, indicative_price, auction_share):
    """Use only data available at the auction cutoff. Missing inputs stay unknown."""
    if auction_share is not None and (type(auction_share) not in (int, float)
                                      or not math.isfinite(auction_share) or auction_share < 0):
        raise ValueError("竞价量占比应为非负的小数")
    gap = price_change(opening, previous_close)
    pull = None if indicative_price is None else price_change(opening, indicative_price)
    ratio = None if auction_share is None else round(auction_share, 4)
    return {
        "previous_close": previous_close, "opening": opening, "indicative_price": indicative_price,
        "gap_pct": gap, "pull_pct": pull, "auction_share": ratio,
        "warnings": auction_warnings(gap, pull, ratio),
    }


def observe_price(previous_close, opening, price):
    """A new observation never changes the auction check."""
    return {"price": price, "vs_previous_close_pct": price_change(price, previous_close),
            "vs_open_pct": price_change(price, opening)}


def demo():
    # Two alternative prior closes. Only the promotion rate changes.
    contexts = []
    for continued in (5, 2):
        inputs = dict(limit_up_count=40, max_height=3, promotion_rate=continued / 10,
                      break_rate=.20, money_effect=.01)
        stage, _ = classify_stage(inputs)
        contexts.append(dict(inputs, continued=continued, stage=stage))

    previous, opening = 10.00, 10.40
    return {
        "synthetic": True,
        "previous_session_comparison": contexts,
        "auction_0926": review_open(previous, opening, 10.80, .04),
        "snapshot_1000": observe_price(previous, opening, 10.10),
        "close_1500": observe_price(previous, opening, 9.90),
    }


def render_demo():
    result = demo()
    strong, weak = result["previous_session_comparison"]
    a = result["auction_0926"]
    now, end = result["snapshot_1000"], result["close_1500"]
    css = (Path(__file__).resolve().parents[1] / "ashare_assistant" / "stock.css").read_text(encoding="utf-8")
    flags = a["warnings"]
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>市场情绪与高开低走 · A 股智能交易助手</title><style>{css}
.strip div {{display:block}}
@media(max-width:480px) {{h1 {{font-size:22px}}}}
</style></head>
<body><main>
<header><b>A 股智能交易助手　/　市场情绪与高开低走</b><span>虚构行情　·　按时间回看</span></header>
<div class="hero">
  <div class="identity">
    <h1>还涨 1%，怎么走弱了？</h1>
    <p>昨收 {a["previous_close"]:.2f} 元，今天高开 {a["gap_pct"]:g}%。到十点，股价回到了 {now["price"]:.2f} 元。</p>
  </div>
  <aside><strong>同一个价格，和谁比？</strong>
    <ul><li>相比昨收　{now["vs_previous_close_pct"]:+.2f}%</li>
        <li>相比今天开盘　{now["vs_open_pct"]:+.2f}%</li></ul>
  </aside>
</div>
<section>
  <small>开盘前　/　看上一交易日的短线情绪</small>
  <h2>同样有 40 只股票涨停，强势股还能继续吗？</h2>
  <p>假设前天收盘时，有 10 只股票已连续至少两天涨停。到了昨天收盘，其中几只还能涨停？</p>
  <div class="strip">
    <div>情形一　{strong["continued"]} 只继续涨停<b>晋级率 {strong["promotion_rate"]:.0%}　·　{strong["stage"]}</b></div>
    <div>情形二　{weak["continued"]} 只继续涨停<b>晋级率 {weak["promotion_rate"]:.0%}　·　{weak["stage"]}</b></div>
  </div>
  <p>两种情形只改变晋级率。第二种情形里，老面孔少了，说明这批强势股的势头在减弱。这个判断描述一组股票，不能推断下面这只股票会怎么走。</p>
  <details><summary>判断时还用了哪些数据？</summary>
    <p>两组的最高连板都是 3 板，前一天涨停的股票到昨天平均上涨 1%。昨天共有 50 只股票触及涨停，其中 10 只没能保持到收盘，炸板率是 20%。炸板率供对照，这次分类由晋级率和连板高度区分。</p>
  </details>
</section>
<div class="pair">
  <section>
    <small>09:26　/　看集合竞价</small>
    <h2>为什么高开也会收到提醒？</h2>
    <p>9:20 前最后一条行情里，买方最高报价是 {a["indicative_price"]:.2f} 元。实际开盘 {a["opening"]:.2f} 元，虽然高于昨收，却低于这笔报价。</p>
    <ul>
      <li>相对报价变化 <b>{a["pull_pct"]:+.2f}%</b>。竞价回落提醒{'已触发' if flags["price_fade"] else '未触发'}。</li>
      <li>竞价成交量占昨天全天的 <b>{a["auction_share"]:.0%}</b>。爆量高开提醒{'已触发' if flags["heavy_volume"] else '未触发'}。</li>
    </ul>
    <p class="muted">两条提醒只用了开盘时已知的数据。当时还不知道收盘价。</p>
  </section>
  <section>
    <small>10:00　/　看开盘后的实际价格</small>
    <h2>开盘后涨幅收窄了</h2>
    <p>从开盘的 {a["opening"]:.2f} 元到 {now["price"]:.2f} 元，股价已经回落。此时仍高于昨收，全天会怎么收还没有答案。</p>
    <details><summary>等到 15:00，再看收盘结果</summary>
      <p>收盘 {end["price"]:.2f} 元，比昨收变化 {end["vs_previous_close_pct"]:+.2f}%，比开盘变化 {end["vs_open_pct"]:+.2f}%。这一天高开后收在昨收下方。</p>
      <p class="muted">这里只比较三个时点，无法判断中途是否反弹过。价格变化也不等于实际交易盈亏。</p>
    </details>
  </section>
</div>
<footer>本页只复盘虚构数据。市场情绪、竞价提醒和个股价格分别展示，不预测涨跌，不发出交易指令。</footer>
</main></body></html>'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path)
    args = parser.parse_args()
    if args.html:
        if args.html.suffix.lower() != ".html":
            parser.error("choose an .html file")
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_demo(), encoding="utf-8")
    else:
        print(json.dumps(demo(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
