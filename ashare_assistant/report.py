"""Render local reconciliation results as a self-contained HTML document."""

from __future__ import annotations

from decimal import Decimal
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile


REVIEW_STATES = {
    "CLOSED_VERIFIED": ("成交与费用已核实", "verified"),
    "WAITING_FOR_RECEIPT": ("缺少成交回执", "waiting"),
    "AWAITING_FEE_RECONCILIATION": ("费用待核对", "waiting"),
    "PARTIAL_EXIT_VERIFIED": ("部分卖出", "neutral"),
    "ENTRY_FILLED_VERIFIED": ("已买入，待卖出", "neutral"),
    "ORDER_NO_FILL_VERIFIED": ("委托未成交", "neutral"),
    "REVIEW_REQUIRED": ("需人工核对", "waiting"),
}
PENDING_STATES = {"WAITING_FOR_RECEIPT", "AWAITING_FEE_RECONCILIATION", "REVIEW_REQUIRED"}
FEE_NAMES = {
    "commission": "佣金",
    "tax": "印花税",
    "transfer_fee": "过户费",
    "other_fee": "其他费用",
}
REVIEW_REASONS = {
    "MULTIPLE_ACCOUNTS_FOR_PLAN": "记录涉及多个券商账户",
    "FILL_AMOUNT_PRICE_MISMATCH": "成交金额与数量、单价不一致",
    "SELL_BEFORE_BUY_OR_T1_OR_OVERSELL": "卖出时间或数量与可卖持仓不一致",
    "ORDER_FILL_QUANTITY_MISMATCH": "委托回执与实际成交数量不一致",
    "ORDER_FILL_SIDE_MISMATCH": "同一委托的买卖方向不一致",
    "ORDER_FILL_CODE_MISMATCH": "委托与成交的证券代码不一致",
    "ORDER_STATUS_MISMATCH": "委托状态无法确认该成交数量",
    "UNMATCHED_FILL_ORDER": "成交记录未匹配到当日委托",
}
RISK_LEVELS = {"Low": "低", "Medium": "中", "High": "高", "Unacceptable": "不可接受"}
OUTCOME_STATES = {"complete": "已读取 5 条后续日线", "partial": "后续日线不足 5 条", "pending": "等待后续日线"}


def money(value: Decimal | None, *, signed: bool = False) -> str:
    if value is None:
        return "—"
    if signed:
        return f"{value:+,.2f}"
    return f"{value:,.2f}"


def metric(label: str, value: str | int, note: str) -> str:
    return f'''<div class="metric">
    <dt>{escape(label)}</dt>
    <dd class="metric-value">{escape(str(value))}</dd>
    <dd class="metric-note">{escape(note)}</dd>
</div>'''


def review_row(row: dict) -> str:
    state = row["sample_status"]
    label, style = REVIEW_STATES.get(state, (state, "neutral"))
    reasons = []
    if row["missing_fee_fields"]:
        missing_fees = "、".join(FEE_NAMES.get(field, field) for field in row["missing_fee_fields"])
        reasons.append(f"缺少{missing_fees}")
    if row["ambiguity_note"]:
        reasons.extend(REVIEW_REASONS.get(reason, reason) for reason in row["ambiguity_note"].split(";"))
    if row.get("review_lines"):
        reasons.append("回执 CSV 第 " + "、".join(map(str, row["review_lines"])) + " 行")
    note = f'<span class="subtext">{escape("；".join(reasons))}</span>' if reasons else ""
    fills = (
        f'{row["entry_filled_qty"]:,} / {row["exit_filled_qty"]:,}'
        if row["receipt_evidence"] else "— / —"
    )
    if state in {"ENTRY_FILLED_VERIFIED", "PARTIAL_EXIT_VERIFIED"}:
        remaining = row["entry_filled_qty"] - row["exit_filled_qty"]
        fills += f'<span class="subtext">尚有 {remaining:,} 股未卖出</span>'
    prices = " / ".join(
        "—" if row[field] is None else f"{row[field]:,.4f}".rstrip("0").rstrip(".")
        for field in ("entry_avg_price", "exit_avg_price")
    )
    observed_at = row["observed_at"]
    return f'''<tr>
    <th scope="row"><span class="code">{escape(row["code"])}</span>
        <span class="subtext">{escape(row["signal_id"])}</span>
        <time class="subtext" datetime="{escape(observed_at)}">{escape(observed_at[:16].replace("T", " "))}</time></th>
    <td><span class="status {style}">{escape(label)}</span>{note}</td>
    <td class="number">{fills}</td>
    <td class="number">{prices}</td>
    <td class="number">{money(row["realized_gross_pnl"], signed=True)}</td>
    <td class="number">{money(row["fees_total"])}</td>
    <td class="number">{money(row["realized_net_pnl"], signed=True)}</td>
</tr>'''


def demo_sections(demo: dict) -> str:
    from core.market_state import MarketStateDetector

    market = demo["market"]
    state = MarketStateDetector.STATES.get(market["market_state"], market["market_state"])
    risk = RISK_LEVELS.get(demo["risk"]["risk_level"], demo["risk"]["risk_level"])
    outcome = demo["historical_outcome"]
    outcome_label = OUTCOME_STATES.get(outcome["status"], outcome["status"])
    windows = (
        ("第 1 条日线", "return_close_close_1d"),
        ("第 3 条日线", "return_3d"),
        ("第 5 条日线", "return_5d"),
    )
    performance = []
    for label, key in windows:
        value = outcome.get(key)
        display = "—" if value is None else f"{value:+.2f}%"
        performance.append(metric(label, display, "相对信号日收盘价"))

    return f'''<div class="context" id="context">
    <section class="panel">
        <h2>行情快照</h2>
        <dl class="readings">
            <div><dt>盘面判定</dt><dd>{escape(state)}</dd></div>
            <div><dt>盘面规则评分</dt><dd>{market["confidence"]:.2f} / 1</dd></div>
            <div><dt>风险分级</dt><dd>{escape(risk)}</dd></div>
        </dl>
        <p class="muted">样例假设成功概率为 {demo["risk"]["success_probability"]:.0%}，失败时损失比例为 {demo["risk"]["loss_fraction_if_failed"]:.0%}。风险等级由这两项输入决定。</p>
        <p class="muted">上涨和下跌家数合计 {market["breadth_count"]:,} 家。盘面评分仅反映规则匹配程度，无法用来预测胜率。</p>
    </section>
    <section class="panel">
        <h2>历史信号回看</h2>
        <p class="muted">{escape(outcome_label)}，未核对交易日历。以下为样例收盘价的变化。</p>
        <dl class="performance">{''.join(performance)}</dl>
    </section>
</div>'''


def render_report(review: dict, *, demo: dict | None = None) -> str:
    rows = review["signals"]
    verified = [row["realized_net_pnl"] for row in rows if row["sample_status"] == "CLOSED_VERIFIED"]
    pending = sum(
        row["sample_status"] in PENDING_STATES or bool(row["missing_fee_fields"]) for row in rows
    )
    total = sum(verified, Decimal(0)) if verified else None
    source = "内置虚构数据" if demo is not None else "本地导入数据"
    metrics = (
        metric("信号记录", len(rows), f"{len(verified)} 条成交与费用已核实"),
        metric("已核实净盈亏（元）", money(total, signed=True), "仅汇总已核实的已结束交易"),
        metric("待核对信号", pending, f'未关联回执 {review["unlinked_receipts"]} 条，去重 {review["duplicate_receipts"]} 条'),
    )
    extra = demo_sections(demo) if demo is not None else ""
    css = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    return f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>交易复盘报告 · A 股智能交易助手</title>
<style>{css}</style>
</head>
<body>
<header class="site-header">
    <div class="container masthead">
        <span class="brand">A 股智能交易助手</span>
        <span class="source">{source}</span>
    </div>
</header>
<main class="container">
    <div class="page-heading">
        <h1>交易复盘报告</h1>
        <p>核对成交、费用和净盈亏，找出需要补充的回执。</p>
    </div>
    <dl class="metrics">{''.join(metrics)}</dl>

    <section class="panel" aria-labelledby="review-heading">
        <div class="panel-heading">
            <h2 id="review-heading">成交对账</h2>
            <p class="muted">按信号关联券商回执。部分卖出时可核对剩余股数，净盈亏在全部卖出且费用齐全后显示。</p>
        </div>
        <div class="table-wrap" tabindex="0" role="region" aria-label="成交对账明细">
            <table>
                <thead><tr><th scope="col">证券代码 / 信号</th><th scope="col">核对结果</th>
                    <th scope="col" class="number">买入 / 卖出股数</th>
                    <th scope="col" class="number">买入 / 卖出均价</th>
                    <th scope="col" class="number">毛盈亏（元）</th>
                    <th scope="col" class="number">费用（元）</th>
                    <th scope="col" class="number">净盈亏（元）</th></tr></thead>
                <tbody>{''.join(review_row(row) for row in rows)}</tbody>
            </table>
        </div>
    </section>

    {extra}
    <details class="provenance">
        <summary>核对输入文件指纹</summary>
        <dl>
            <dt>信号 CSV · SHA-256</dt><dd><code>{escape(review["inputs"]["signals_sha256"])}</code></dd>
            <dt>成交回执 CSV · SHA-256</dt><dd><code>{escape(review["inputs"]["receipts_sha256"])}</code></dd>
        </dl>
    </details>
</main>
</body>
</html>
'''


def write_report(path: Path, review: dict, *, demo: dict | None = None) -> None:
    if path.suffix.lower() != ".html":
        raise ValueError("the report output path must have an .html extension")
    content = render_report(review, demo=demo)
    path.parent.mkdir(parents=True, exist_ok=True)
    output = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary_path = Path(output.name)
    try:
        with output:
            output.write(content)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)
