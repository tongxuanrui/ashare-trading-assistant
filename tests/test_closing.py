"""Run the offline closing-flow calculator with its actual browser CSV reader."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js required for browser calculations")
HEADER = "code,date,time,id,side,amount\n"
ROW = "000001,2026-01-08,14:55:00,001,B,0.01"


def screen(*texts):
    script = """
    require('./examples/watchlist.js');
    require('./examples/closing.js');
    const inputs = JSON.parse(require('fs').readFileSync(0, 'utf8'));
    const results = inputs.map(text => {
      try { return Closing.screen(text); }
      catch (error) { return {error: error.message}; }
    });
    process.stdout.write(JSON.stringify([Closing.sample, results]));
    """
    run = subprocess.run(
        [NODE, "-e", script], input=json.dumps(texts), capture_output=True,
        cwd=ROOT, encoding="utf-8", check=True, timeout=15,
    )
    return json.loads(run.stdout)


def test_local_sample_and_download_match_the_fictional_report():
    csv = (ROOT / "examples/closing.csv").read_text(encoding="utf-8")
    stock = json.loads((ROOT / "examples/stock.json").read_text(encoding="utf-8"))
    flow = stock["intraday"]
    sample, [result] = screen(csv)
    assert sample == csv
    assert stock["synthetic"] is True
    assert result == {
        "code": stock["code"], "date": stock["date"], "count": len(csv.splitlines()) - 1,
        "net": flow["buy_amount"] - flow["sell_amount"],
        "big": flow["big_buy"] - flow["big_sell"],
        "prev": flow["net_prev_5m"], "last": flow["net_5m"], "tail": -2_000_000,
    }


def test_unsorted_session_edges_same_second_trades_and_exact_threshold():
    rows = [
        "15:00:00,001,S,300000.00", "14:55:00,1,B,299999.99",
        "14:54:59,002,S,0.30", "14:50:00,003,B,0.1", "14:50:00,004,B,0.20",
        "14:49:59,005,B,300000.01", "13:00:00,006,S,1",
        "09:30:00,007,B,2", '11:30:00,"008,a",S,3',
    ]
    csv = HEADER + "".join("000001,2026-01-08," + row + "\n" for row in rows)
    _, [result] = screen("\ufeff" + csv.replace("\n", "\r\n"))
    assert result == {
        "code": "000001", "date": "2026-01-08", "count": 9,
        "net": 299998, "big": 0.01, "prev": 0, "last": -0.01, "tail": -0.01,
    }


def test_missing_window_is_unknown_even_if_another_window_is_net_zero():
    _, results = screen(
        HEADER + ROW.replace("14:55", "09:31"),
        HEADER + ROW.replace("14:55", "14:50"),
        HEADER + ROW + "\n" + ROW.replace(",001,B", ",002,S"),
    )
    assert [(r["prev"], r["last"], r["tail"]) for r in results] == [
        (None, None, None), (0.01, None, None), (None, 0, None),
    ]
    assert all(r["big"] == 0 for r in results)


def test_invisible_ids_cannot_hide_a_missing_or_duplicate_trade_number():
    hidden = ["\u200b", "001\u200b", "0\ufeff01", "001\u2060", "\u00ad", "00\u200e1"]
    _, results = screen(*(HEADER + ROW + "\n" + ROW.replace(",001,", f",{i},") for i in hidden))
    assert all(r.get("error") for r in results)


def test_bad_rows_reject_the_entire_import():
    invalid = [HEADER, "", HEADER + ROW + ",extra", HEADER.replace("side", "time") + ROW,
               HEADER.rstrip() + ",extra\n" + ROW + ",extra"]
    for original, bad_values in [
        ("000001", ["1", "00000x", "000001.SZ"]),
        ("2026-01-08", ["2026-01-10", "2026-01-11", "2026-02-29", "2026-1-8", "0000-01-03"]),
        ("14:55:00", ["09:29:59", "11:30:01", "12:30:00", "15:00:01", "13:60:00", "14:52:60", "9:31:00"]),
        (",001,", [",,", ",   ,"]), (",B,", [",b,", ",N,", ",,"]),
        ("0.01", ["", "0", "0.00", "-1", "+1", ".5", "1.", "0.001", "1e5", "NaN", "Infinity",
                  "99999999999999", "90071992547409.91"]),
    ]:
        invalid.extend(HEADER + ROW.replace(original, value) for value in bad_values)
    second = ROW.replace(",001,", ",002,")
    invalid.extend(HEADER + ROW + "\n" + other for other in [
        ROW, ROW.replace(",B,", ",S,"), second.replace("000001", "000002"),
        second.replace("2026-01-08", "2026-01-09"),
    ])
    invalid.append((HEADER + ROW + "\n" + second).replace("0.01", "50000000000000"))
    _, results = screen(*invalid)
    for text, result in zip(invalid, results, strict=True):
        assert result.get("error"), text
