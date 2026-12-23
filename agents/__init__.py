"""历史分析模块。公开版命令位于 ashare_assistant，扩展依赖与验证范围见 docs/EXTENSIONS.md。"""


def get_legacy_market_client():
    """在扫描之前检查旧接口，避免把接口缺失当成无异动。"""
    from core import tushare_client

    factory = getattr(tushare_client, "get_client", None)
    if not callable(factory):
        raise RuntimeError(
            "历史实时扫描依赖未公开的 core.tushare_client.get_client，详见 docs/EXTENSIONS.md"
        )
    return factory()
