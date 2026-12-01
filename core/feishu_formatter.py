"""
飞书消息格式化模块

统一格式化新闻和预警消息
"""
from datetime import datetime
from typing import List, Optional

def format_news_card(title: str, content: str, source: str, time_str: str, 
                     impact_score: int = 0, related_stocks: List[str] = None) -> dict:
    """
    格式化单条财经新闻卡片（蓝色）
    
    Args:
        title: 新闻标题
        content: 新闻内容
        source: 来源（财联社、东方财富等）
        time_str: 时间（如 12:28）
        impact_score: 影响力分数（0-100）
        related_stocks: 相关股票列表
    """
    # 截断内容，避免过长
    content_display = content[:150] + '...' if len(content) > 150 else content
    
    # 相关股票标签
    stock_tags = ""
    if related_stocks:
        stock_tags = " ".join([f"`{s}`" for s in related_stocks[:3]])
    
    # 影响力标识
    impact_badge = ""
    if impact_score >= 80:
        impact_badge = "🔴 重大"
    elif impact_score >= 60:
        impact_badge = "🟠 重要"
    elif impact_score >= 40:
        impact_badge = "🟡 一般"
    
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"📰 {source}"
                },
                "template": "blue"
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": f"**{title}**\n\n{content_display}"
                    }
                },
                {"tag": "hr"},
                {
                    "tag": "note",
                    "elements": [
                        {
                            "tag": "lark_md",
                            "content": f"⏰ {datetime.now().strftime('%Y-%m-%d')} {time_str}  |  {impact_badge}  |  影响力: {impact_score}/100\n{stock_tags}"
                        }
                    ]
                }
            ]
        }
    }


def format_merged_news_card(news_list: List[dict], source: str = "财联社") -> dict:
    """
    格式化合并新闻卡片（多条新闻合并成一条）
    
    Args:
        news_list: 新闻列表，每条包含 title, content, time_str, impact_score, related_stocks
        source: 来源
    
    Returns:
        合并后的卡片
    """
    if not news_list:
        return None
    
    # 构建新闻内容
    news_content = ""
    total_impact = 0
    all_stocks = set()
    
    for i, news in enumerate(news_list, 1):
        title = news.get('title', '')
        impact = news.get('impact_score', 0)
        time_str = news.get('time_str', '')
        related = news.get('related_stocks', [])
        
        total_impact += impact
        if related:
            all_stocks.update(related)
        
        # 影响力标识
        impact_emoji = ""
        if impact >= 80:
            impact_emoji = "🔴"
        elif impact >= 60:
            impact_emoji = "🟠"
        elif impact >= 40:
            impact_emoji = "🟡"
        
        # 相关股票
        stock_str = ""
        if related:
            stock_str = " | 关联: " + " ".join([f"`{s}`" for s in related[:2]])
        
        news_content += f"**{i}.** {impact_emoji} {title[:40]}{'...' if len(title) > 40 else ''}\n"
        news_content += f"    ⏰ {time_str}  |  影响力: {impact}/100{stock_str}\n\n"
    
    # 平均影响力
    avg_impact = int(total_impact / len(news_list))
    
    # 总体影响力标识
    impact_badge = ""
    if avg_impact >= 80:
        impact_badge = "🔴 重大"
    elif avg_impact >= 60:
        impact_badge = "🟠 重要"
    elif avg_impact >= 40:
        impact_badge = "🟡 一般"
    
    # 所有关联股票汇总
    all_stock_str = ""
    if all_stocks:
        all_stock_str = " ".join([f"`{s}`" for s in list(all_stocks)[:5]])
    
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"📰 {source} 快讯 ({len(news_list)}条)"
                },
                "template": "blue"
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": news_content.strip()
                    }
                },
                {"tag": "hr"},
                {
                    "tag": "note",
                    "elements": [
                        {
                            "tag": "lark_md",
                            "content": f"📅 {datetime.now().strftime('%Y-%m-%d')}  |  {impact_badge}  |  平均影响力: {avg_impact}/100\n{all_stock_str}"
                        }
                    ]
                }
            ]
        }
    }


def format_alert_card(stock_name: str, stock_code: str, current_price: float, 
                      change_pct: float, alert_type: str, message: str,
                      stop_loss: Optional[float] = None) -> dict:
    """
    格式化股票预警卡片（红色）
    
    Args:
        stock_name: 股票名称
        stock_code: 股票代码
        current_price: 当前价格
        change_pct: 涨跌幅（%）
        alert_type: 预警类型（止损/加仓/减仓/涨停等）
        message: 预警消息
        stop_loss: 止损位（可选）
    """
    # 涨跌标识
    if change_pct > 0:
        change_emoji = "📈"
        change_str = f"+{change_pct:.2f}%"
    elif change_pct < 0:
        change_emoji = "📉"
        change_str = f"{change_pct:.2f}%"
    else:
        change_emoji = "➖"
        change_str = "0.00%"
    
    # 预警类型标识
    alert_emojis = {
        "止损": "🚨",
        "止盈": "💰",
        "加仓": "📥",
        "减仓": "📤",
        "涨停": "🔥",
        "跌停": "❄️",
        "突破": "🚀",
        "异动": "⚡"
    }
    alert_emoji = alert_emojis.get(alert_type, "🔔")
    
    # 构建内容
    content = f"**{stock_name} ({stock_code})**\n"
    content += f"现价: {current_price:.2f}  |  涨跌: {change_str} {change_emoji}\n\n"
    content += f"{alert_emoji} {message}"
    
    if stop_loss:
        content += f"\n📍 止损位: {stop_loss:.2f}"
    
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"{alert_emoji} 股票{alert_type}预警"
                },
                "template": "red"
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": content
                    }
                },
                {"tag": "hr"},
                {
                    "tag": "note",
                    "elements": [
                        {
                            "tag": "plain_text",
                            "content": f"推送时间: {datetime.now().strftime('%m-%d %H:%M:%S')}"
                        }
                    ]
                }
            ]
        }
    }


def format_premarket_card(indices: dict, holdings: list, alerts: list) -> dict:
    """
    格式化盘前简报卡片
    
    Args:
        indices: 大盘指数数据
        holdings: 持仓列表
        alerts: 预警列表
    """
    # 大盘部分
    index_content = ""
    for name, data in indices.items():
        emoji = "📈" if data['change'] > 0 else "📉"
        index_content += f"**{name}**: {data['price']:.2f}  {data['change']:+.2f}% {emoji}\n"
    
    # 持仓部分
    holding_content = ""
    for h in holdings:
        emoji = "📈" if h['change'] > 0 else "📉"
        holding_content += f"**{h['name']}**: {h['price']:.2f}  {h['change']:+.2f}% {emoji}\n"
    
    elements = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"**📊 大盘概况**\n{index_content}"
            }
        },
        {"tag": "hr"}
    ]
    
    if holding_content:
        elements.append({
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"**💼 持仓跟踪**\n{holding_content}"
            }
        })
        elements.append({"tag": "hr"})
    
    if alerts:
        alert_text = "\n".join([f"⚠️ {a}" for a in alerts[:3]])
        elements.append({
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"**🚨 预警**\n{alert_text}"
            }
        })
    
    elements.append({
        "tag": "note",
        "elements": [
            {
                "tag": "plain_text",
                "content": f"📅 {datetime.now().strftime('%Y-%m-%d')} 盘前简报"
            }
        ]
    })
    
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": "📅 盘前简报"
                },
                "template": "blue"
            },
            "elements": elements
        }
    }


# 快捷函数
def _deliver_payload(webhook: str, payload: dict, event_type: str) -> bool:
    """Route the approved Feishu target through the audited Supervisor queue."""
    from core.notification_gateway import enqueue_payload, is_managed_webhook

    if is_managed_webhook(webhook):
        return enqueue_payload(
            payload,
            source="core.feishu_formatter",
            event_type=event_type,
        )

    # Explicitly different external webhooks keep legacy compatibility.  They
    # are outside the user-approved managed Feishu target.
    import requests

    response = requests.post(
        webhook,
        json=payload,
        headers={"Content-Type": "application/json"},
        timeout=10,
    )
    return response.json().get("code") == 0


def send_news(webhook: str, auto_match: bool = True, strict_match: bool = True, **kwargs) -> bool:
    """
    发送新闻卡片
    
    Args:
        webhook: 飞书机器人webhook
        auto_match: 是否自动识别关联股票（默认True）
        strict_match: 是否使用严格匹配模式（默认True，只匹配内容中明确提到的股票）
        **kwargs: 其他参数传递给format_news_card
    """
    from core.stock_matcher import find_related_stocks
    
    # 自动识别关联股票
    if auto_match and 'related_stocks' not in kwargs:
        title = kwargs.get('title', '')
        content = kwargs.get('content', '')
        kwargs['related_stocks'] = find_related_stocks(title, content, strict_mode=strict_match)
    
    payload = format_news_card(**kwargs)
    try:
        return _deliver_payload(webhook, payload, "news")
    except:
        return False


def send_alert(webhook: str, **kwargs) -> bool:
    """发送预警卡片"""
    payload = format_alert_card(**kwargs)
    try:
        return _deliver_payload(webhook, payload, "alert")
    except:
        return False


def send_merged_news(webhook: str, news_list: List[dict], source: str = "财联社", 
                     auto_match: bool = True, strict_match: bool = True) -> bool:
    """
    发送合并新闻卡片（多条新闻合并成一条）
    
    Args:
        webhook: 飞书机器人webhook
        news_list: 新闻列表，每条包含 title, content, time_str, impact_score
        source: 来源
        auto_match: 是否自动识别关联股票
        strict_match: 是否使用严格匹配模式
    
    Returns:
        是否发送成功
    """
    from core.stock_matcher import find_related_stocks
    
    if not news_list:
        return False
    
    # 为每条新闻自动识别关联股票
    if auto_match:
        for news in news_list:
            if 'related_stocks' not in news:
                news['related_stocks'] = find_related_stocks(
                    news.get('title', ''),
                    news.get('content', ''),
                    strict_mode=strict_match
                )
    
    payload = format_merged_news_card(news_list, source)
    if not payload:
        return False
    
    try:
        return _deliver_payload(webhook, payload, "merged_news")
    except:
        return False
