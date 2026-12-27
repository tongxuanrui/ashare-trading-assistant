"""Compare the built-in screen with a team's extra rules on fictional snapshots."""

from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

from ashare_assistant.signal_review import recent_sessions
from ashare_assistant.stock import build_stock_report


def _closing_net(flow):
    """Only reuse a ten-minute total backed by both checked periods."""
    if flow.get("status") not in ("checked", "review"):
        return None
    values = [flow.get(key) for key in ("net_prev_5m", "net_5m", "net_10m")]
    if None in values:
        return None
    if any(type(v) not in (int, float) or not -(2**46) < v < 2**46 for v in values):
        raise ValueError("尾盘净额需为有效金额")
    previous, last, total = (Decimal(str(v)) for v in values)
    if any(v * 100 % 1 for v in (previous, last, total)):
        raise ValueError("尾盘净额最多两位小数")
    if previous + last != total:
        raise ValueError("尾盘净额与两段五分钟净额不一致")
    return total


def team_screen(report, industry_changes):
    """Apply a second screen without changing the original evidence or version."""
    stock = report["stock"]
    change = stock.get("change_pct")
    if type(change) not in (int, float) or not -100 <= change <= 100_000:
        raise ValueError("个股涨跌幅应以百分数填写")
    industry = industry_changes.get((stock["date"], stock["code"]))
    if industry is not None and (
        type(industry) not in (int, float) or not -100 <= industry <= 100_000
    ):
        raise ValueError("行业涨跌幅应以百分数填写")

    # Replace these two conditions with your own research rules.
    net = _closing_net(report["flow"])
    checks = {
        "跑赢所属行业": None if industry is None else change > industry,
        "尾盘十分钟净买入": None if net is None else net > 0,
    }
    selection = report["selection"]
    status = selection["status"]
    if status == "candidate":
        base = selection.get("checks")
        if (not isinstance(base, list) or len(base) != 4
                or any(not isinstance(c, dict) or c.get("passed") is not True
                       or not isinstance(c.get("name"), str) or not c["name"].strip() for c in base)
                or len({c["name"].strip() for c in base}) != 4):
            raise ValueError("初筛结论与四项检查结果不一致")
        try:
            recent_sessions(selection.get("dates"), stock["date"])
        except ValueError as exc:
            raise ValueError(f"初筛日期无效，{exc}") from exc
    if status == "insufficient" or None in checks.values():
        verdict = "待补数据"
    elif status != "candidate":
        verdict = "未通过初筛"
    elif all(checks.values()):
        verdict = "进入团队名单"
    else:
        verdict = "仅通过初筛"
    return {
        "code": stock["code"], "date": stock["date"],
        "base_version": stock["version"], "team_version": "sector-close-v1",
        "base_result": report["selection"]["label"], "checks": checks,
        "team_result": verdict, "review": report["review"]["priority"],
    }


def sample_inputs():
    """Keep the four base checks fixed and vary industry strength or closing flow."""
    base = json.loads(Path(__file__).with_name("stock.json").read_text(encoding="utf-8"))
    for code, name, industry, last_five in (
        ("990001", "样本甲", 3.0, 2_000_000),
        ("990002", "样本乙", 3.0, 5_000_000),
        ("990003", "样本丙", 5.0, 5_000_000),
    ):
        snapshot = deepcopy(base)
        # Do not attribute the original stock's past signals to another security.
        snapshot.update(code=code, name=name, previous_signals=[])
        snapshot["intraday"]["net_5m"] = last_five
        yield snapshot, industry


def sample_reports():
    for snapshot, industry in sample_inputs():
        name, code = snapshot["name"], snapshot["code"]
        industry_changes = {(snapshot["date"], code): industry}
        yield name, team_screen(build_stock_report(snapshot), industry_changes)


if __name__ == "__main__":
    print("三只虚构股票都涨了 4%。先检查评分、价格、日资金和大单，再按团队条件筛选。")
    print("AB 是这四项初筛的代号。")
    for name, result in sample_reports():
        labels = {True: "是", False: "否", None: "待补数据"}
        detail = "  ".join(f"{key}？{labels[value]}" for key, value in result["checks"].items())
        print(f"{name}  {result['base_result']}  {detail}  →  {result['team_result']}  ·  {result['review']}")
    print("团队名单仅供研究。三个样本都缺少同股历史记录，入选后仍需补充证据。")
