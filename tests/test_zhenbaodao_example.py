"""Exercise the published example against both scanners with synthetic data."""

from datetime import date
from pathlib import Path
import subprocess
import sys

from core import channel_b_scanner as ab
from core import zb_early_observation as early
from examples import zhenbaodao as demo


def test_example_output():
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "examples.zhenbaodao"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True,
        encoding="utf-8", check=True, timeout=30,
    )
    assert "虚构样本" in result.stdout
    for expected in ("甲  AB 候选", "乙  提前观察", "丙  未入选", "丁  数据不足"):
        assert expected in result.stdout


def test_demo_agrees_with_scan_and_observation(monkeypatch):
    # Supply only the external inputs. Both real scanner paths decide membership.
    dates = demo.DATES
    data = {f"X{i:05}": case for i, case in enumerate(demo.CASES)}
    pool = [(code, name) for code, (name, _, _) in data.items()]
    snapshot = {
        "quality": {"quality_passed": True, "result_codes": list(data)},
        "results": [
            dict(code=code, score=demo.SCORES[-1], l2_date=dates[-1],
                 pma20=pma20, pct_chg=1, close=10)
            for code, (_, pma20, _) in data.items()
        ],
    }
    scores = [
        {"trade_date": date.fromisoformat(day).isoformat(), "score": score}
        for day, score in zip(dates, demo.SCORES, strict=True)
    ]
    daily = {d: {"net": v} for d, v in zip(dates, demo.FLOW, strict=True)}
    ticks = {
        code: {d: v for d, v in zip(dates, values, strict=True) if v is not None}
        for code, (_, _, values) in data.items()
    }
    observed_ticks = {
        code: {d: {"net": value, "complete": True} for d, value in days.items()}
        for code, days in ticks.items()
    }
    for module in (ab, early):
        monkeypatch.setattr(module, "recent_trade_dates", lambda *a, **kw: dates)
        monkeypatch.setattr(module, "snapshot_path_for_date", lambda *a, **kw: None)
        monkeypatch.setattr(module, "load_v52_snapshot", lambda *a, **kw: snapshot)
        monkeypatch.setattr(module, "load_daily_score_history", lambda codes: dict.fromkeys(codes, scores))
        monkeypatch.setattr(module, "collect_moneyflow", lambda *a: dict.fromkeys(data, daily))
    monkeypatch.setattr(ab, "active_watchlist_pairs", lambda: pool)
    monkeypatch.setattr(ab, "collect_ch_main_flow", lambda *a, **kw: ticks)
    monkeypatch.setattr(ab, "collect_quotes", lambda *a: dict.fromkeys(data, {"close": 10, "pct": 1}))
    monkeypatch.setattr(early, "load_pg_ch_flow", lambda *a: observed_ticks)

    as_of = date.fromisoformat(dates[-1])
    confirmed = ab.scan(as_of=as_of, pro=object())
    observed = early.scan_early_observations(as_of=as_of, pool_pairs=pool, pro=object())
    labels = {name: demo.explain(pos, values)[0] for name, pos, values in data.values()}
    assert [r["name"] for r in confirmed] == [n for n, label in labels.items() if label == "AB 候选"] == ["甲"]
    assert [r["name"] for r in observed] == [n for n, label in labels.items() if label == "提前观察"] == ["乙"]
    assert observed[0]["missing_gates"] == ["CH"]
    assert observed[0]["formal_ab"] is False
