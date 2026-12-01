"""Business services with optional integrations loaded on demand."""

from importlib import import_module

_EXPORTS = {
    "BaseCrawler": "services.news.base",
    "CrawlerResult": "services.news.base",
    "NewsScheduler": "services.news.scheduler",
    "NewsFilter": "services.news.filter",
}
__all__ = list(_EXPORTS)


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(name)
    return getattr(import_module(_EXPORTS[name]), name)
