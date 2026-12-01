"""
飞书 webhook 直推 — 使用适配器模式统一格式转换
"""
import logging
from typing import Any, Dict, List, Union

from core.notification_gateway import enqueue_payload
from .feishu_adapter import (
    FeishuAdapterFactory, NewsItem, AlertItem, ReportItem,
    adapt_message as _adapt_message
)

logger = logging.getLogger("scheduled_push.pusher")


def _post(payload: dict) -> bool:
    """兼容入口：持久入队，由Supervisor唯一外发。"""
    try:
        return enqueue_payload(payload, source="scheduled_push", event_type="scheduled")
    except Exception as exc:
        logger.error("推送入队异常: %s", exc)
        return False


def push_text(content: str, title: str = "") -> bool:
    """
    推送纯文本消息
    
    Args:
        content: 消息内容
        title: 可选标题
    """
    payload = _adapt_message(content, "text", title=title)
    return _post(payload)


def push_card(card: dict) -> bool:
    """
    推送卡片消息（原始格式，兼容旧代码）
    
    如果 card 已经是完整 payload，直接发送
    否则包装成标准格式
    """
    if "msg_type" in card:
        return _post(card)
    return _post({"msg_type": "interactive", "card": card})


def push_card_batch(title: str, news_list: list, source: str = "财联社",
                    show_impact_score: bool = True,
                    show_related_stocks: bool = True, **kwargs) -> bool:
    """
    推送新闻列表（聚合卡片）
    
    使用适配器统一转换格式
    """
    if not news_list:
        return True
    
    # 将 dict list 转为 NewsItem list
    items = []
    for news in news_list:
        item = NewsItem(
            title=news.get("title", ""),
            summary=news.get("summary", ""),
            time=news.get("time", "--:--"),
            impact_score=news.get("impact_score", 75) or 75,
            related_stocks=news.get("related_stocks", []),
            source=source
        )
        items.append(item)
    
    # 使用适配器转换
    payload = _adapt_message(items, "news", title=title)
    return _post(payload)


def push_news_item(title: str, summary: str = "", time: str = "",
                   impact_score: int = 0, related_stocks: List[str] = None,
                   source: str = "") -> bool:
    """
    推送单条新闻（便捷函数）
    """
    item = NewsItem(
        title=title,
        summary=summary,
        time=time,
        impact_score=impact_score,
        related_stocks=related_stocks or [],
        source=source
    )
    payload = _adapt_message([item], "news")
    return _post(payload)


def push_alert(stock_name: str, stock_code: str, current_price: float,
               change_pct: float, alert_type: str, message: str,
               reason: str = "", suggestion: str = "") -> bool:
    """
    推送股票预警（使用适配器）
    """
    alert = AlertItem(
        stock_name=stock_name,
        stock_code=stock_code,
        current_price=current_price,
        change_pct=change_pct,
        alert_type=alert_type,
        message=message,
        reason=reason,
        suggestion=suggestion
    )
    payload = _adapt_message(alert, "alert")
    return _post(payload)


def push_report(title: str, content: str, report_type: str = "summary") -> bool:
    """
    推送报告（盘前简报、收盘复盘等）
    """
    report = ReportItem(
        title=title,
        content=content,
        report_type=report_type
    )
    payload = _adapt_message(report, "report")
    return _post(payload)


def push_raw(data: Any, message_type: str = "auto", **kwargs) -> bool:
    """
    通用推送接口 - 自动适配格式
    
    Args:
        data: 任意数据（新闻列表、预警对象、文本等）
        message_type: 消息类型 (news/alert/report/text/auto)
        **kwargs: 额外参数
    
    使用示例:
        # 新闻列表
        push_raw(news_list, "news", title="📰 快讯")
        
        # 预警
        push_raw(alert_item, "alert")
        
        # 报告
        push_raw(report_item, "report")
        
        # 纯文本
        push_raw("简单消息", "text")
        
        # 自动检测
        push_raw(data, "auto")
    """
    try:
        payload = FeishuAdapterFactory.adapt(data, message_type, **kwargs).to_payload()
        return _post(payload)
    except Exception as e:
        logger.error(f"适配并推送失败: {e}")
        # 兜底：文本推送
        try:
            return push_text(str(data))
        except:
            return False


# ═══════════════════════════════════════════════════════════
# 兼容旧接口
# ═══════════════════════════════════════════════════════════

# 保持原有函数签名兼容
def send_text_message(content: str, group: str = "default") -> bool:
    """兼容 feishu_bot.send_text_message"""
    return push_text(content)


def send_card_message(card: dict, group: str = "default") -> bool:
    """兼容 feishu_bot.send_card_message"""
    return push_card(card)
