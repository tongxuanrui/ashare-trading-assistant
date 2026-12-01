"""
消息队列消费者

由Agent（我）调用，消费并发送消息
"""

import logging
from typing import List
from core.message_queue import dequeue, mark_sent, mark_failed, QueueMessage

logger = logging.getLogger(__name__)


def consume_messages(limit: int = 10) -> List[str]:
    """
    消费消息队列中的消息
    
    Args:
        limit: 最多消费多少条
        
    Returns:
        发送的消息内容列表（用于Agent直接回复）
    """
    messages = dequeue(limit)
    if not messages:
        return []
    
    results = []
    for msg in messages:
        try:
            # 格式化消息
            formatted = _format_for_display(msg)
            results.append(formatted)
            
            # 标记为已发送
            mark_sent(msg.id)
            logger.info(f"消息已消费 [#{msg.id}]: {msg.title[:30]}...")
            
        except Exception as e:
            logger.error(f"消费失败 [#{msg.id}]: {e}")
            mark_failed(msg.id, str(e))
    
    return results


def _format_for_display(msg: QueueMessage) -> str:
    """将队列消息格式化为可显示的文本"""
    lines = []
    
    # 根据影响力等级添加标识
    if msg.impact_score >= 80:
        lines.append(f"🚨 重大 {msg.msg_type.upper()}")
    elif msg.impact_score >= 70:
        lines.append(f"⚠️ 重要 {msg.msg_type.upper()}")
    elif msg.impact_score >= 60:
        lines.append(f"📢 {msg.msg_type.upper()}")
    else:
        lines.append(f"📰 {msg.msg_type.upper()}")
    
    lines.append("━━━━━━━━━━━━━━━━━━━━━")
    lines.append(msg.content)
    
    if msg.source:
        lines.append(f"\n来源: {msg.source}")
    
    if msg.related_stocks:
        lines.append(f"相关: {', '.join(msg.related_stocks)}")
    
    return "\n".join(lines)


def get_pending_messages() -> int:
    """获取待处理消息数量"""
    from core.message_queue import get_pending_count
    return get_pending_count()


def check_and_notify() -> List[str]:
    """
    检查队列并返回待发送消息（用于心跳）
    
    Returns:
        如果有消息，返回格式化后的消息列表
        如果没有，返回空列表
    """
    count = get_pending_messages()
    if count == 0:
        return []
    
    logger.info(f"发现 {count} 条待处理消息")
    return consume_messages(limit=5)  # 每次最多处理5条
