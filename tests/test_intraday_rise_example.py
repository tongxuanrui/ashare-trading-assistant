"""Keep the fictional comparisons in the screening guide reproducible."""

from dataclasses import replace

from core.force_analyzer import analyze_main_force_behavior
from examples import intraday_rise as demo


def test_same_day_change_different_speed_and_large_trades():
    a, b, c, d = demo.CASES
    assert demo.scan_examples() == {"甲", "乙", "丙"}
    high = ["诱多警告", "高位缩量拉涨"]
    assert demo.inspect_snapshot(a) == ("主力共振买入", [])
    assert demo.inspect_snapshot(b) == ("诱多出货", high)
    assert demo.inspect_snapshot(c) == ("洗盘吸筹", high)
    assert demo.inspect_snapshot(d) == demo.inspect_snapshot(b)


def test_distribution_label_does_not_establish_high_price():
    near_average = replace(demo.HIGH, ma20=10.20)
    assert demo.inspect_snapshot(near_average) == ("诱多出货", [])


def test_short_window_is_insufficient_for_session_label():
    result = analyze_main_force_behavior(
        {"window_scope": "30s", "net_amt": -15_000_000, "big_net_amt": -8_000_000},
        price_chg=demo.DAY_CHANGE,
    )
    assert result["behavior"] == "数据窗口不足"


def test_example_output(capsys):
    demo.main()
    output = capsys.readouterr().out
    assert "虚构样本" in output and "仅供研究" in output
    assert "甲  触发异动" in output and "+1.96%" in output
    assert "乙  触发异动" in output and "+9.47%" in output
    assert "丙  触发异动" in output and "丁  未触发异动" in output
