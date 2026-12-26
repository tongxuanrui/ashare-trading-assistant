import json
from pathlib import Path

import pytest

from examples.team_batch import main, screen_files
from examples.team_screen import sample_inputs


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
HEADER = "date,code,change_pct\n"


def test_documented_command(capsys):
    main(["--input", str(EXAMPLES / "stock.json"), "--industry", str(EXAMPLES / "industry.csv")])
    result = json.loads(capsys.readouterr().out)
    assert result["schema"] == "team-screen-v1"
    row, = result["results"]
    assert row["code"] == "000000" and row["synthetic"]
    assert row["team_result"] == "仅通过初筛" and row["review"] == "优先复核"
    assert row["base_version"] != row["team_version"]
    assert row["base_reason"] and row["reasons"] and row["missing"]


def test_batch_matches_by_code_and_date(tmp_path):
    paths = []
    for stock, _ in sample_inputs():
        path = tmp_path / (stock["code"] + ".json")
        path.write_text(json.dumps(stock), encoding="utf-8")
        paths.append(path)
    industry = tmp_path / "sector.csv"
    industry.write_text(HEADER + "2026-01-08,990002,3\n2026-01-07,990001,3\n", encoding="utf-8-sig")
    rows = screen_files(paths, industry)["results"]
    assert [r["team_result"] for r in rows] == ["待补数据", "进入团队名单", "待补数据"]
    assert "行业" in rows[0]["missing"][-1]
    with pytest.raises(ValueError, match="重复"):
        screen_files(paths + paths, industry)
    stock["synthetic"] = False
    paths[-1].write_text(json.dumps(stock), encoding="utf-8")
    with pytest.raises(ValueError, match="分开"):
        screen_files(paths, industry)


@pytest.mark.parametrize("record", [
    "2026-01-08,000000,nan", "2026-01-08,123,3", "2026-01-08,000000,3%",
    "2026-01-08,000000,1\n2026-01-08,000000,2", "2026-01-08,000000",
    "2026-01-08,000000,0_1", "2026-01-10,000000,3",
])
def test_no_partial_json_on_invalid_industry(tmp_path, capsys, record):
    path = tmp_path / "bad.csv"
    path.write_text(HEADER + record, encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        main(["--input", str(EXAMPLES / "stock.json"), "--industry", str(path)])
    assert error.value.code == 2 and not capsys.readouterr().out


def test_missing_industry_change_differs_from_flat_market(tmp_path):
    stock, _ = list(sample_inputs())[1]
    path = tmp_path / "stock.json"
    path.write_text(json.dumps(stock), encoding="utf-8")
    industry = tmp_path / "sector.csv"
    for value, verdict in [("", "待补数据"), ("0", "进入团队名单")]:
        industry.write_text(HEADER + "2026-01-08,990002," + value, encoding="utf-8")
        row, = screen_files([path], industry)["results"]
        assert row["team_result"] == verdict
        assert any("行业" in note for note in row["missing"]) == (value == "")


def test_cross_stock_feed_in_second_file_cannot_publish_a_partial_batch(tmp_path, capsys):
    stock, _ = list(sample_inputs())[1]
    stock["intraday"]["code"] = "990003"
    path = tmp_path / "another.json"
    path.write_text(json.dumps(stock), encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        main(["--input", str(EXAMPLES / "stock.json"), str(path), "--industry", str(EXAMPLES / "industry.csv")])
    output = capsys.readouterr()
    assert error.value.code == 2 and not output.out and "intraday.code" in output.err
