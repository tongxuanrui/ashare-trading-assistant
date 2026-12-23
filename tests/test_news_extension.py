"""新闻扩展的离线兼容测试。安装 requirements-news.txt 后执行全部用例。"""

import subprocess
import sys
from pathlib import Path

import pytest


def test_missing_dependency_explains_optional_install():
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", "import sys; sys.path.insert(0, '.'); import services.news"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True,
    )
    assert result.returncode != 0
    assert b"requirements-news.txt" in result.stderr


def test_news_model_and_memory_repository():
    pydantic = pytest.importorskip("pydantic", minversion="2")
    from services.news import MemoryRepository, News

    fields = dict(id="example", source="offline", title="示例", content="测试文本")
    news = News(**fields)
    repository = MemoryRepository()
    assert repository.save(news)
    assert repository.get_by_id("example") == news
    with pytest.raises(pydantic.ValidationError):
        News(**fields, impact_score=101)


def test_old_multi_source_adapter_fails_explicitly(monkeypatch):
    pytest.importorskip("pydantic", minversion="2")
    from services.news.simple_service import SimpleNewsService

    monkeypatch.setitem(sys.modules, "services.news.crawlers", None)
    with pytest.raises(RuntimeError, match="services.news.crawlers"):
        SimpleNewsService()
