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
])
def test_no_partial_json_on_invalid_industry(tmp_path, capsys, record):
    path = tmp_path / "bad.csv"
    path.write_text(HEADER + record, encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        main(["--input", str(EXAMPLES / "stock.json"), "--industry", str(path)])
    assert error.value.code == 2 and not capsys.readouterr().out
