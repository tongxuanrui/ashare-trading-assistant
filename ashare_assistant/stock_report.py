"""Standalone, script-free view of the same evidence returned by the stock CLI."""

from html import escape
from pathlib import Path


def _list(lines):
    return "<ul>" + "".join(f"<li>{escape(line)}</li>" for line in lines) + "</ul>"


def _checks(selection):
    rows = []
    for check in selection["checks"]:
        tone, state = {True: ("ok", "通过"), False: ("risk", "未通过"), None: ("", "缺数据")}[check["passed"]]
        rows.append(f'''<li><b>{escape(check["name"])}</b><span class="tag {tone}">{state}</span>
          <p>{escape(check["detail"])}</p></li>''')
    return '<ol class="checks">' + "".join(rows) + "</ol>"


def _history(history):
    rows = ""
    for sample in history["rows"]:
        change = sample["return_pct"]
        rows += f'''<tr><td>{escape(sample["signal_date"])}</td>
        <td>{escape(sample["known_on"])}</td>
        <td class="{'down' if change < 0 else ''}">{change:+.2f}%</td>
        <td>{sample["low_pct"]:+.2f}%</td></tr>'''
    if not rows:
        return "<p>没有已到期且可比的同股、同版本信号。</p>"
    return f'''<p>最近 {history["window"]} 次中有 {history["positive"]} 次为正。
        最近连续 {history["streak"]} 次未转正。</p>
      <div class="scroll"><table>
        <thead><tr><th>信号日</th><th>结果已知日</th><th>第 3 日收盘</th><th>期间最低点</th></tr></thead>
        <tbody>{rows}</tbody>
      </table></div>
      <p class="muted">两列变化均以信号后首个交易日开盘价为起点。价格持平也计入未转正，未扣费，未假设真实成交。</p>'''


def _weights(market):
    if not market["weights"]:
        return ""
    rows = []
    for w in market["weights"]:
        delta = w["adjusted"] - w["base"]
        tone = "down" if delta < 0 else "up" if delta > 0 else ""
        rows.append(f'''<tr><td>{escape(w["name"])}</td><td>{w["base"]:.2f}</td>
            <td><b>{w["adjusted"]:.2f}</b></td><td class="{tone}">{delta:+.2f}</td>
            <td>{escape(w["reason"])}</td></tr>''')
    return f'''<details><summary>查看全部 {len(rows)} 项策略的调整依据</summary>
        <div class="scroll"><table class="weights">
        <thead><tr><th>研究策略</th><th>预设</th><th>当前</th><th>变化</th><th>原因</th></tr></thead>
        <tbody>{"".join(rows)}</tbody></table></div></details>'''


def render_stock(result: dict) -> str:
    s, review, selection = result["stock"], result["review"], result["selection"]
    flow, market, hist = result["flow"], result["market"], result["history"]
    css = Path(__file__).with_name("stock.css").read_text(encoding="utf-8")
    priority = escape(review["priority"])
    verdict = "通过四项初筛" if selection["status"] == "candidate" else selection["label"]
    attention = "risk" if review["reasons"] else ""
    notes = list(review["reasons"]) or ["未触发本报告的优先复核条件。"]
    if hist["streak"] >= 2:
        returns = "、".join(f'{r["return_pct"]:+.2f}%' for r in reversed(hist["rows"][:2]))
        notes[0] = f"最近两次信号从次日开盘到第 3 日收盘分别为 {returns}。"
    if review["missing"] and len(notes) < 3:
        notes.append(review["missing"][0])
    gaps = ""
    if review["missing"]:
        gaps = f'<details><summary>待补证据与数据限制（{len(review["missing"])}）</summary>{_list(review["missing"])}</details>'
    flow_notes = flow["facts"] + result["price_volume"]["facts"] + flow["missing"]
    label = "缺少可靠的逐笔成交数据"
    if "net_10m" in flow:
        if flow["net_10m"] <= 0:
            label = "最后 10 分钟合计仍未转正"
        elif flow["net_5m"] <= 0:
            label = "最近 5 分钟买盘转弱"
        else:
            label = "最近 5 分钟及两段合计均为净买"
    sample = "虚构样本" if s["synthetic"] else "用户提供的数据"
    highlights = "".join(
        f'<div><span>{escape(w["name"])}</span><b>{w["base"]:.2f} → {w["adjusted"]:.2f}</b></div>'
        for w in market["weights"] if w["key"] in {"breakout_volume", "mean_reversion", "main_force_accum"}
    )
    market_box = f'<div class="strip">{highlights}</div>' if highlights else ""
    dates = "、".join(selection["dates"]) or "未提供"
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(s["name"])} · 个股研究报告</title><style>{css}</style></head>
<body><main>
<header><b>▥　A 股智能交易助手　/　个股研究报告</b><span>{sample}　·　{escape(s["date"])} 收盘</span></header>
<div class="hero">
  <div class="identity">
    <div class="ticker"><h1>{escape(s["name"])}</h1><span>{escape(s["code"])}</span></div>
    <p>收盘 <b>{s["close"]:.2f} 元</b>　当日 {s["change_pct"]:+.2f}%　20 日均线 {s["ma20"]:.2f} 元</p>
    <h2>{escape(verdict)} <span class="tag {attention}">{priority}</span></h2>
    <p>{escape(selection["reason"])}</p>
  </div>
  <aside><strong>哪些情况值得再查？</strong>{_list(notes)}</aside>
</div>
<div class="pair">
  <section><small>01　选股依据</small><h2>哪些条件达到了？</h2>
    {_checks(selection)}
    <p class="muted">核对日期为 {escape(dates)}。评分由输入数据提供，分数不代表上涨概率。本页只检查这只股票，未进行全市场排名。</p>
  </section>
  <section><small>02　资金与卖压</small><h2>{label}</h2>
    {_list(flow_notes)}
    <p class="muted">{'成交规则标签「' + escape(flow['label']) + '」。' if flow.get('label') else ''}单笔大小无法识别交易者。盘中按 30 万元划分大单，选股按 100 万元划分。</p>
  </section>
</div>
<section><small>03　同股历史复盘　/　{escape(s["version"])}</small>
  <h2>过去的信号表现如何？</h2>
  <p>可比 {hist["total"]} 条　·　待到期或缺数据 {hist["pending"]} 条　·　其他股票或版本 {hist["other"]} 条</p>
  {_history(hist)}
  <p class="muted">最近连续 2 次未转正，或满 10 次后最近 10 次中正向比例低于 55%，会提高本报告的人工复核优先级。原始筛选结果保持不变。</p>
</section>
<section><small>04　策略权重　/　{escape(market["state_name"])}</small>
  <h2>当前盘面怎样影响研究权重？</h2>
  <p>{escape(market["reason"])}</p>{market_box}
  <p class="muted">{escape(market["note"])}</p>{_weights(market)}
</section>
{gaps}
<footer>仅供研究。历史表现不预测未来，报告不会改写策略、发布信号或提交订单。</footer>
</main></body></html>'''
