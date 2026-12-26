"""Exercise optional services without credentials, network or production databases."""

from importlib.util import find_spec, module_from_spec
import sqlite3
import sys
from unittest.mock import Mock
import urllib.request

import pytest
import requests


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("REALTIME_NEWS_API_KEY", "EMOTION_API_KEY", "EMOTION_API_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(requests, "get", Mock())
    monkeypatch.setattr(requests, "post", Mock())
    monkeypatch.setattr(urllib.request, "urlopen", Mock())


def load(name):
    # Read the test environment even if another test imported this module earlier.
    spec = find_spec(name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("value", [None, "  "])
def test_unconfigured_news_skips_all_requests(monkeypatch, value):
    if value is not None:
        monkeypatch.setenv("REALTIME_NEWS_API_KEY", value)
    news = load("core.news_source")
    sentiment = load("core.sentiment_source")
    impact = load("core.impact_analyzer")
    assert news.get_market_news() == news.get_market_news_all() == []
    assert news.get_market_news_range("2026-01-05 09:30:00", "2026-01-05 10:00:00") == []
    assert news.get_stock_news("000000") == []
    assert news.push_morning_news() == 0
    assert sentiment.get_sentiment_rank() == sentiment.get_stock_factor("000000") == {}
    assert sentiment.get_sector_heat() == []
    assert impact.impact_analysis("示例行业") == []

    from core import news_engine

    monkeypatch.setitem(sys.modules, "core.news_source", news)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE news_records(created_at TEXT)")
    monkeypatch.setattr(news_engine, "sqlite3", Mock(connect=Mock(return_value=db)))
    assert len(news_engine.check_and_backfill()) == 3
    requests.get.assert_not_called()
    urllib.request.urlopen.assert_not_called()
    requests.post.assert_not_called()


def test_configured_news_uses_only_its_own_key(monkeypatch):
    monkeypatch.setenv("REALTIME_NEWS_API_KEY", "offline-news")
    monkeypatch.setenv("EMOTION_API_URL", "https://emotion.invalid/analyze")
    news = load("core.news_source")
    sentiment = load("core.sentiment_source")
    requests.get.return_value.status_code = 200
    requests.get.return_value.json.return_value = [{"title": "示例"}]
    assert news.get_stock_news("000000") == [{"title": "示例"}]
    assert requests.get.call_args.kwargs["params"]["api_key"] == "offline-news"
    urllib.request.urlopen.return_value.read.return_value = b'{"signals":[{"stock_code":"000000"}]}'
    assert sentiment.get_sentiment_rank() == {"000000": 1}
    assert "api_key=offline-news" in urllib.request.urlopen.call_args.args[0]
    assert load("services.emotion.emotion_client").analyze_news("示例") is None
    requests.post.assert_not_called()


def test_impact_analysis_only_runs_when_invoked(monkeypatch):
    monkeypatch.setenv("REALTIME_NEWS_API_KEY", "offline-news")
    impact = load("core.impact_analyzer")
    requests.get.assert_not_called()
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE supply_chain(tier, stock_code, stock_name, role, chain_name, is_active)")
    monkeypatch.setattr(impact, "sqlite3", Mock(connect=Mock(return_value=db)))
    monkeypatch.setattr(impact, "active_watchlist_pairs", lambda: [("000000", "示例")])
    requests.get.return_value.status_code = 200
    requests.get.return_value.json.return_value = {"factors": {"sector_resonance_30m": 0.6}}
    assert impact.impact_analysis("示例行业") == [(2, "000000", "示例", 0.6, 0, 0)]
    assert requests.get.call_args.kwargs["params"]["api_key"] == "offline-news"


def test_emotion_needs_a_service_url_and_separate_key(monkeypatch):
    monkeypatch.setenv("EMOTION_API_KEY", "offline-emotion")
    emotion = load("services.emotion.emotion_client")
    assert emotion.analyze_news("示例") is None
    placeholder = emotion.EmotionClient("https://emotion.example.com/api/analyze")
    assert placeholder.analyze_text("示例") is None
    requests.post.assert_not_called()
    requests.post.return_value.json.return_value = {"emotion_score": 60}
    client = emotion.EmotionClient("https://emotion.invalid/analyze")
    assert client.analyze_news("示例")["emotion_score"] == 60
    assert requests.post.call_args.kwargs["headers"]["Authorization"] == "Bearer offline-emotion"
