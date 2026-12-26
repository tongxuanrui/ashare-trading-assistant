"""Compare independent intraday rules on fictional snapshots at the same cutoff.

Run python -m examples.intraday_rise from the project root. Only the market
feed is simulated. No live quotes, portfolio, notifications or orders are used.
"""

from dataclasses import dataclass, replace
from unittest.mock import patch

from core.five_dimension import calculate_five_dimension_score
from core.force_analyzer import analyze_main_force_behavior
from youzi.scanner import anomaly


@dataclass(frozen=True)
class Snapshot:
    name: str
    speed: float  # One-minute percentage change supplied by the example feed.
    vol_ratio: float
    ma20: float
    net_amt: int  # Session-to-date active buy minus sell amounts in yuan.
    big_net_amt: int
    net_mf: int  # Separate daily flow series in units of 10,000 yuan.


PRICE = 10.40
DAY_CHANGE = 4.0  # Previous close 10.00, same for all four samples.
HIGH = Snapshot("乙", 3.2, 0.4, 9.50, -15_000_000, -8_000_000, -1200)
CASES = (
    Snapshot("甲", 3.2, 1.8, 10.20, 15_000_000, 8_000_000, 1200),
    HIGH,
    replace(HIGH, name="丙", big_net_amt=8_000_000),
    replace(HIGH, name="丁", speed=0.1),
)


def scan_examples():
    """Replace the empty feed only for this call to the real anomaly scanner."""
    with patch.object(anomaly, "get_source") as source:
        source.return_value.get_market_anomaly.return_value = [
            {"code": f"DEMO{i}", "name": s.name, "speed": s.speed, "vol_ratio": s.vol_ratio}
            for i, s in enumerate(CASES)
        ]
        return {hit["name"] for hit in anomaly.scan()}


def inspect_snapshot(sample):
    flows = {
        "window_scope": "full_session_cumulative",
        "net_amt": sample.net_amt,
        "big_net_amt": sample.big_net_amt,
    }
    behavior = analyze_main_force_behavior(flows, price_chg=DAY_CHANGE)["behavior"]
    technical = calculate_five_dimension_score(
        price=PRICE, ma20=sample.ma20, net_mf=sample.net_mf, vol_ratio=sample.vol_ratio,
    )["details"]["technical"]
    # Show only the two relevant rule names, without inventing a combined score.
    warnings = [
        label for label in ("诱多警告", "高位缩量拉涨")
        if any(line.startswith(label) for line in technical)
    ]
    return behavior, warnings


def main():
    print("盘中拉升 · 虚构样本，昨收 10.00 元，现价 10.40 元，日涨幅均为 4%")
    print("整体和大单净额从开盘累计，正数为主动净买，负数为主动净卖。")
    hits = scan_examples()
    for s in CASES:
        behavior, warnings = inspect_snapshot(s)
        status = "触发异动" if s.name in hits else "未触发异动"
        print(
            f"\n{s.name}  {status}  近一分钟 {s.speed:+.1f}%  量比 {s.vol_ratio:.1f}"
            f"  较 20 日均线 {(PRICE / s.ma20 - 1):+.2%}"
        )
        print(
            f"    整体 {s.net_amt / 10000:+.0f} 万元  大单 {s.big_net_amt / 10000:+.0f} 万元"
            f"  成交标签「{behavior}」"
        )
        print(f"    独立资金流 {s.net_mf:+d} 万元  位置与量能提示  {'、'.join(warnings) or '无'}")
    print("\n对比乙和丙，只改大单方向。对比乙和丁，只改涨速。")
    print("各项规则独立计算。标签无法证明谁在出货或吸筹，仅供研究。")


if __name__ == "__main__":
    main()
