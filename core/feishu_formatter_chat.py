"""
对话版飞书消息格式化模块

保留建议版本
"""
from datetime import datetime
from typing import List, Optional, Dict

def format_intraday_chat(stocks_data: List[Dict], time_str: str = None) -> dict:
    """
    对话版盘中监控推送 - 保留建议
    """
    if not time_str:
        time_str = datetime.now().strftime('%H:%M')
    
    # 分类股票
    high_surge = []      # ≥5%
    moderate_surge = []  # 2-5%
    small_change = []    # -2% ~ 2%
    decline = []         # <-2%
    
    for stock in stocks_data:
        change = stock.get('change_pct', 0)
        if change >= 5:
            high_surge.append(stock)
        elif change >= 2:
            moderate_surge.append(stock)
        elif change <= -2:
            decline.append(stock)
        else:
            small_change.append(stock)
    
    # 构建内容
    content_parts = []
    
    # 1. 时间
    content_parts.append(f"📱 {time_str} 盘中快讯\n")
    
    # 2. 大涨
    if high_surge:
        content_parts.append("🔥 涨疯了：")
        for stock in high_surge[:2]:
            name = stock.get('name', '')
            change = stock.get('change_pct', 0)
            price = stock.get('price', 0)
            content_parts.append(f"  {name} +{change:.1f}% ({price:.2f})")
        content_parts.append("涨太猛，别追 👀")
    
    # 3. 小涨
    if moderate_surge:
        content_parts.append("\n📈 还不错：")
        for stock in moderate_surge[:3]:
            name = stock.get('name', '')
            change = stock.get('change_pct', 0)
            content_parts.append(f"  {name} +{change:.1f}%")
    
    # 4. 下跌
    if decline:
        content_parts.append("\n📉 下跌：")
        for stock in decline[:3]:
            name = stock.get('name', '')
            change = stock.get('change_pct', 0)
            content_parts.append(f"  {name} {change:.1f}%")
    
    # 5. 建议
    if high_surge:
        content_parts.append("\n⚠️ 有股票涨疯了，追高风险大，再等等")
    
    full_content = "\n".join(content_parts)
    
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"📱 {time_str} 盘中快讯"
                },
                "template": "blue"
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": full_content
                    }
                }
            ]
        }
    }


def format_premarket_chat(indices: Dict, watchlist_data: List[Dict], date_str: str = None) -> dict:
    """
    对话版盘前简报
    """
    if not date_str:
        date_str = datetime.now().strftime('%m-%d')
    
    content_parts = []
    
    # 1. 大盘概况
    if indices:
        content_parts.append("**📊 大盘情况：**")
        for name, data in indices.items():
            emoji = "📈" if data.get('change', 0) > 0 else "📉"
            content_parts.append(f"{emoji} {name} {data.get('price', 0):.0f} ({data.get('change', 0):+.2f}%)")
    
    # 2. 监控股
    if watchlist_data:
        content_parts.append("\n**📋 监控股：**")
        sorted_by_change = sorted(watchlist_data, key=lambda x: x.get('change_pct', 0), reverse=True)
        for stock in sorted_by_change[:5]:
            name = stock.get('name', '')
            change = stock.get('change_pct', 0)
            pre_close = stock.get('pre_close', 0)
            emoji = "📈" if change > 0 else "📉" if change < 0 else "➡️"
            content_parts.append(f"{emoji} {name} {pre_close:.2f} ({change:+.1f}%)")
    
    # 3. 策略建议
    avg_change = sum(d.get('change', 0) for d in indices.values()) / len(indices) if indices else 0
    if avg_change > 1:
        content_parts.append("\n💡 策略：大盘强势，关注突破机会")
    elif avg_change < -1:
        content_parts.append("\n💡 策略：大盘弱势，控制仓位")
    else:
        content_parts.append("\n💡 策略：震荡行情，等方向明确")
    
    full_content = "\n".join(content_parts)
    
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"📅 {date_str} 盘前简报"
                },
                "template": "blue"
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": full_content
                    }
                }
            ]
        }
    }


def format_alert_chat(stock_name: str, price: float, change_pct: float, 
                      alert_type: str, reason: str, **kwargs) -> dict:
    """
    对话版预警推送
    """
    color_map = {
        '止损': 'red',
        '止盈': 'green',
        '突破': 'blue',
        '异动': 'orange'
    }
    template = color_map.get(alert_type, 'blue')
    
    emoji = "🚨" if alert_type in ['止损', '异动'] else "✅" if alert_type == '止盈' else "📢"
    
    content_parts = []
    
    # 1. 股票信息
    content_parts.append(f"**{stock_name}** {price:.2f} ({change_pct:+.2f}%)")
    
    # 2. 预警类型
    content_parts.append(f"{emoji} {alert_type}")
    
    # 3. 原因
    if reason:
        content_parts.append(f"原因：{reason}")
    
    # 4. 附加信息
    if '止损位' in kwargs:
        content_parts.append(f"止损位：{kwargs['止损位']}")
    if '止盈位' in kwargs:
        content_parts.append(f"止盈位：{kwargs['止盈位']}")
    if '建议' in kwargs:
        content_parts.append(f"\n💡 {kwargs['建议']}")
    
    full_content = "\n".join(content_parts)
    
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"{emoji} {stock_name} {alert_type}"
                },
                "template": template
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": full_content
                    }
                }
            ]
        }
    }


def format_closing_chat(daily_summary: Dict) -> dict:
    """
    对话版收盘复盘
    """
    date_str = daily_summary.get('date', datetime.now().strftime('%m-%d'))
    
    content_parts = []
    
    # 1. 今日盈亏
    pnl = daily_summary.get('pnl', 0)
    pnl_pct = daily_summary.get('pnl_pct', 0)
    emoji = "📈" if pnl >= 0 else "📉"
    content_parts.append(f"{emoji} 今日盈亏：{pnl:+.0f} ({pnl_pct:+.2f}%)")
    
    # 2. 持仓概况
    holdings = daily_summary.get('holdings', [])
    if holdings:
        content_parts.append("\n**📋 持仓：**")
        for h in holdings[:5]:
            name = h.get('name', '')
            change = h.get('change_pct', 0)
            content_parts.append(f"  {name} {change:+.1f}%")
    
    # 3. 操作记录
    trades = daily_summary.get('trades', [])
    if trades:
        content_parts.append("\n**📝 操作：**")
        for t in trades[:3]:
            content_parts.append(f"  {t}")
    
    # 4. 明日计划
    tomorrow = daily_summary.get('tomorrow_plan')
    if tomorrow:
        content_parts.append(f"\n**📅 明天：** {tomorrow}")
    
    full_content = "\n".join(content_parts)
    
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"📊 {date_str} 收盘复盘"
                },
                "template": "blue"
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": full_content
                    }
                }
            ]
        }
    }


def format_simple_text(content: str, title: str = None) -> dict:
    """
    简单文本消息
    """
    if title:
        full_content = f"**{title}**\n\n{content}"
    else:
        full_content = content
    
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": full_content
                    }
                }
            ]
        }
    }
