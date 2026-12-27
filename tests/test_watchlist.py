"""Check the browser screener offline, with no third-party JavaScript packages."""

import csv
import json
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
CSV = (ROOT / "examples/watchlist.csv").read_text(encoding="utf-8")
NODE = shutil.which("node")


def run_js(expression, data=None):
    if not NODE:
        pytest.skip("Node.js is optional for the browser checks")
    script = """
        require('./examples/watchlist.js');
        const {sample, screen, parseCSV, maxBytes} = globalThis.Watchlist;
        const data = JSON.parse(require('fs').readFileSync(0, 'utf8'));
        function failure(fn) {
          try { fn(); } catch (e) { if (e.name === 'Error') return e.message; throw e; }
          return null;
        }
        console.log(JSON.stringify(""" + expression + "));"
    result = subprocess.run(
        [NODE, "-e", script], cwd=ROOT, input=json.dumps(data), text=True,
        capture_output=True, encoding="utf-8", timeout=15, check=True,
    )
    return json.loads(result.stdout)


def test_download_and_inline_example_match_even_without_node():
    js = (ROOT / "examples/watchlist.js").read_text(encoding="utf-8")
    assert f"const sample = `{CSV}`;" in js
    rows = list(csv.DictReader(CSV.splitlines()))
    assert len(rows) == 80
    assert {r["code"] for r in rows} == {"980001", "980002", "980003", "980004"}


def test_four_screen_outcomes_and_metrics():
    sample, report = run_js("[sample, screen(sample)]")
    assert sample == CSV
    assert report["date"] == "2026-01-30"
    rows = report["rows"]
    assert [(r["trend"]["passed"], r["breakout"]["passed"]) for r in rows] == [
        (True, True), (True, False), (False, True), (False, False),
    ]
    assert all(r["trend"]["reason"] and r["breakout"]["reason"] for r in rows)
    first = rows[0]
    assert first["name"] == "晨光样本" and first["days"] == len(first["prices"]) == 20
    assert [first["ma5"], first["ma10"], first["ma20"]] == [10.084, 10.002, 9.825]
    assert first["changePct"] == 4 and first["volumeRatio"] == 1.8
    assert first["volume"] == 1_800_000 and first["avgVolume5"] == 1_000_000


def test_bom_quoted_names_unordered_dates_and_reusable_parser():
    text = '\ufeff"date",code,volume,name,close\r\n2026-01-06,000001,600,"测试,""甲""",10.2\r\n'
    text += '2026-01-05,000001,500,"测试,""甲""",10\r\n'
    row = run_js("screen(data).rows[0]", text)
    assert row["code"] == "000001" and row["name"] == '测试,"甲"'
    assert row["prices"] == [10, 10.2] and row["changePct"] == 2
    assert row["ma5"] is row["avgVolume5"] is row["volumeRatio"] is None
    assert row["trend"]["passed"] is row["breakout"]["passed"] is None
    assert run_js("parseCSV(data, ['time', 'code'], ['price'])", "code,time\n000007,09:30") == [
        {"code": "000007", "time": "09:30"}
    ]


def test_exact_strict_thresholds_and_prior_five_days_only():
    days = [r["date"] for r in csv.DictReader(CSV.splitlines())][:20]

    def series(closes, last_volume):
        return "code,date,close,volume\n" + "\n".join(
            f"000001,{day},{close},{last_volume if day == days[-1] else 100}"
            for day, close in zip(days[-len(closes):], closes, strict=True)
        )

    rows = run_js("data.map(t => screen(t).rows[0])", [
        series([10] * 5 + [10.2], 151),
        series([10] * 5 + [10.21], 150),
        series([10] * 5 + [10.200001], 150.000001),
        series([10] * 10 + [9] * 5 + [11] * 5, 100),
        series([10] * 10 + [11] * 10, 100),
    ])
    assert [r["breakout"]["passed"] for r in rows[:3]] == [False, False, True]
    assert [(r["changeVsLimit"], r["volumeVsLimit"]) for r in rows[:3]] == [(0, 1), (1, 0), (1, 1)]
    assert rows[2]["ma5"] is not None and rows[2]["trend"]["passed"] is None
    assert [r["trend"]["passed"] for r in rows[3:]] == [False, False]


def test_nearby_prices_and_volumes_preserve_the_exact_comparison_for_display():
    days = [r["date"] for r in csv.DictReader(CSV.splitlines())][:20]
    header = "code,date,close,volume\n"
    text = header + "\n".join(
        f"000001,{d},10,100" for d in days[:-1]
    ) + f"\n000001,{days[-1]},10.000001,100"
    row = run_js("screen(data).rows[0]", text)
    assert row["trend"]["passed"]
    assert row["averages"] == ["10.0000002", "10.0000001", "10.00000005"]
    below = run_js("screen(data).rows[0]", text.replace("10.000001,100", "10.199999,149.999999"))
    assert not below["breakout"]["passed"]
    assert below["changeVsLimit"] == below["volumeVsLimit"] == -1


def test_stale_and_gapped_series_are_not_counted_as_failed_or_passed():
    lines = CSV.splitlines()
    excluded = ("980001,2026-01-30", "980002,2026-01-27", "980003,2026-01-13")
    mixed = [line for line in lines if not line.startswith(excluded)]
    mixed.extend(f"98000{i},2025-12-31,8.00,100," for i in range(1, 5))
    report = run_js("screen(data)", "\n".join(mixed))
    stale, gap, partial, complete = report["rows"]
    assert stale["date"] == "2026-01-29" and report["date"] == "2026-01-30"
    assert stale["changePct"] is stale["ma5"] is None
    assert stale["prices"] == []
    assert gap["prices"] == [19.95, 20, 20.8]
    assert len(partial["prices"]) == 13
    for r in (stale, gap):
        assert r["trend"]["passed"] is r["breakout"]["passed"] is None
    assert "2026-01-27" in gap["breakout"]["reason"]
    assert partial["trend"]["passed"] is None and partial["breakout"]["passed"] is True
    assert complete["days"] == 21 and len(complete["prices"]) == 20
    assert complete["prices"][0] == 7.86 and complete["prices"][-1] == complete["close"]


def test_refuse_bad_rows_instead_of_silently_changing_the_universe():
    header = "code,date,close,volume\n"
    line = "000001,2026-01-05,10,500"
    invalid = [
        "", header, header + line + "\n" + line, header + line + ",",
        "code,date,close,close\n" + line, "code,date,close,__proto__\n" + line,
        header + line.replace("000001", "1"), header + line.replace("01-05", "02-30"),
        header + line.replace("2026", "0000"),
        header + line.replace("01-05", "1-05"), header + line.replace("01-05", "01-10"),
        header + line.replace("01-05", "01-11"), header + line.replace("10,500", "10,0"),
        header + '"000001,2026-01-05,10,500', header + line + "\x00",
    ]
    for value in ("", "NaN", "1e6", "Infinity", "-1", "0", "0.0000001", "9007199254740993"):
        invalid.append(header + line.replace(",10,", f",{value},"))
    for name in ("<img onerror=alert(1)>", "=1+1", "\u202ehidden", "a" * 61, "bad\ufffd"):
        invalid.append("code,date,close,volume,name\n" + line + "," + name)
    errors = run_js("data.map(t => failure(() => screen(t)))", invalid)
    assert all(errors), list(zip(invalid, errors, strict=True))


def test_bounded_file_size_line_length_row_and_stock_counts():
    errors = run_js("""[
        failure(() => screen("中".repeat(Math.floor(maxBytes / 3) + 1))),
        failure(() => screen("0".repeat(4097))),
        failure(() => screen("code,date,close,volume\\n" + "0\\n".repeat(50001))),
        failure(() => screen("code,date,close,volume\\n" + Array.from({length:501},
          (_, i) => String(100000+i) + ",2026-01-05,1,1").join("\\n")))
    ]""")
    assert all(term in error for term, error in zip(["MiB", "4096", "50000", "500"], errors, strict=True))


def test_large_volumes_preserve_the_reported_units_or_fail_clearly():
    header = "code,date,close,volume\n"
    days = [r["date"] for r in csv.DictReader(CSV.splitlines())][:6]
    text = header + "\n".join(f"000001,{d},10,999999999999" for d in days)
    row = run_js("screen(data).rows[0]", text)
    assert row["volume"] == row["avgVolume5"] == 999_999_999_999
    assert row["volumeRatio"] == 1
    bad = [header + f"000001,2026-01-06,{p},{v}" for p, v in [
        ("10", "999999999999.999999"), ("120000000000.123456", "1"),
    ]]
    assert all(run_js("data.map(t => failure(() => screen(t)))", bad))
