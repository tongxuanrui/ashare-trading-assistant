"""只检查公开版能离线执行的部分，不启动调度、行情采集或消息发送。"""

import importlib
import json
import sys
from pathlib import Path

import pytest

from agents.stock_strategy_table import get_stock_config, load_strategy_table


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "stock_strategies.example.json"


@pytest.mark.parametrize("name", [
    "agents.abnormal_move_investigator",
    "agents.daily_strategy_review",
    "agents.intelligence_engine",
    "agents.news_driven_analyzer",
    "scripts.backtest.engine",
    "scripts.backtest_runner",
])
def test_import_without_personal_strategy_file(name, monkeypatch, tmp_path):
    monkeypatch.setenv("ASHARE_STOCK_STRATEGIES", str(tmp_path / "missing.json"))
    assert importlib.import_module(name)


def test_missing_strategies_do_not_create_defaults(monkeypatch):
    monkeypatch.delenv("ASHARE_STOCK_STRATEGIES", raising=False)
    assert load_strategy_table() == {}
    with pytest.raises(KeyError, match="ASHARE_STOCK_STRATEGIES"):
        get_stock_config("EXAMPLE")


def test_live_scans_do_not_treat_missing_client_as_no_signals(monkeypatch):
    from agents import abnormal_move_investigator, intelligence_engine
    from core import tushare_client

    monkeypatch.delattr(tushare_client, "get_client", raising=False)
    monkeypatch.setattr(abnormal_move_investigator, "get_conn", lambda: None)
    monkeypatch.setattr(intelligence_engine, "get_conn", lambda: None)
    with pytest.raises(RuntimeError, match="get_client"):
        abnormal_move_investigator.AbnormalMoveInvestigator().detect_abnormal_moves(["EXAMPLE"])
    with pytest.raises(RuntimeError, match="get_client"):
        intelligence_engine.IntelligenceEngine().detect_sector_rotation()


def test_local_strategy_config_and_report(monkeypatch):
    from agents.daily_strategy_review import DailyStrategyReview

    monkeypatch.setenv("ASHARE_STOCK_STRATEGIES", str(EXAMPLE))
    assert get_stock_config("EXAMPLE").name == "示例标的"
    assert get_stock_config("EXAMPLE").position_ratio == 0
    with pytest.raises(KeyError, match="OTHER"):
        get_stock_config("OTHER")
    # 只连接内存数据库，不使用本地交易数据。
    monkeypatch.setattr("agents.daily_strategy_review.DB_PATH", ":memory:")
    report = DailyStrategyReview()._format_report([], {}, [])
    assert "示例标的" in report


@pytest.mark.parametrize("key, value", [
    ("sector", " "), ("position_ratio", 1.1), ("stop_loss", float("nan")),
    ("take_profit", False), ("concept_keywords", [""]), ("notes", None),
])
def test_invalid_strategies_are_rejected(tmp_path, key, value):
    entries = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    entries["EXAMPLE"][key] = value
    path = tmp_path / "config.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    with pytest.raises(ValueError, match=key):
        load_strategy_table(path)


def test_old_backtest_help_and_missing_adapters(monkeypatch, capsys, tmp_path):
    from scripts import backtest_runner

    monkeypatch.setitem(sys.modules, "utils.data_fetcher", None)
    monkeypatch.setattr("scripts.backtest.engine.CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(sys, "argv", ["backtest_runner", "--help"])
    with pytest.raises(SystemExit) as result:
        backtest_runner.main()
    assert result.value.code == 0
    assert "5%" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["backtest_runner"])
    with pytest.raises(SystemExit) as result:
        backtest_runner.main()
    assert result.value.code == 2
    error = capsys.readouterr().err
    assert "utils.data_fetcher" in error and "stock_scorer" in error
    assert "ashare_assistant outcome" in error
    assert not (tmp_path / "cache").exists()
