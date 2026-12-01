"""
消息格式化器 - 统一消息格式
使用 config/message_format.json 中的配置
"""
import json
import os
from typing import List, Dict, Any, Optional
from datetime import datetime

# 加载配置
CONFIG_PATH = os.path.join(os.path.dirname(__file__), '..', 'config', 'message_format.json')

def load_format_config() -> Dict:
    """加载格式配置"""
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"加载格式配置失败: {e}")
        return {}

# 全局配置
FORMAT_CONFIG = load_format_config()
GLOBAL_RULES = FORMAT_CONFIG.get('global_rules', {})

def get_short_name(name: str) -> str:
    """获取股票简称"""
    # 先从配置中查找
    formats = FORMAT_CONFIG.get('formats', {})
    compact = formats.get('intraday_compact', {})
    rules = compact.get('rules', {})
    name_map = rules.get('name_shorten', {})
    
    if name in name_map:
        return name_map[name]
    
    # 默认简化规则
    return name.replace('股份', '').replace('信息', '').replace('实业', '').replace('矿业', '').replace('软件', '软')

def get_alert_emoji(change: float) -> str:
    """根据涨跌幅获取预警emoji"""
    formats = FORMAT_CONFIG.get('formats', {})
    compact = formats.get('intraday_compact', {})
    rules = compact.get('rules', {})
    thresholds = rules.get('alert_threshold', {'up': 2.0, 'down': -2.0})
    emojis = rules.get('alert_emoji', {'up': '🔴', 'down': '🟢', 'normal': ''})
    
    if change > thresholds.get('up', 2.0):
        return emojis.get('up', '🔴')
    elif change < thresholds.get('down', -2.0):
        return emojis.get('down', '🟢')
    return emojis.get('normal', '')

def is_star_stock(code: str) -> bool:
    """检查是否是重点关注股票"""
    formats = FORMAT_CONFIG.get('formats', {})
    compact = formats.get('intraday_compact', {})
    rules = compact.get('rules', {})
    star_stocks = rules.get('star_stocks', [])
    return code in star_stocks

def format_intraday_compact(
    time: str,
    stocks: List[Dict[str, Any]],
    alerts: Optional[List[str]] = None,
    next_check: Optional[str] = None
) -> str:
    """
    格式化盘中监控紧凑消息
    
    Args:
        time: 当前时间 (如 "13:36")
        stocks: 股票列表 [{name, code, price, change}]
        alerts: 预警列表 (可选)
        next_check: 下次检查时间 (可选)
    
    Returns:
        格式化后的消息文本
    """
    lines = []
    
    # 头部
    lines.append(f"🚨 {time} 盘中监控")
    lines.append("")
    lines.append("📈 股票池")
    
    # 股票列表
    for stock in stocks:
        name = stock.get('name', '')
        code = stock.get('code', '')
        price = stock.get('price', 0)
        change = stock.get('change', 0)
        
        short_name = get_short_name(name)
        emoji = get_alert_emoji(change)
        star = "⭐" if is_star_stock(code) else ""
        
        lines.append(f"{star}{short_name} {price:.2f} {change:+.1f}% {emoji}")
    
    # 预警部分
    if alerts:
        lines.append("")
        lines.append("⚠️ 异动")
        for alert in alerts[:5]:  # 最多5条
            lines.append(alert)
    
    # 底部
    if next_check:
        lines.append("")
        lines.append(f"⏰ {next_check}")
    
    return "\n".join(lines)

def format_closing_report(
    date: str,
    market_summary: str,
    stocks: str,
    alerts: Optional[str] = None,
    operations: Optional[str] = None
) -> str:
    """格式化收盘复盘"""
    lines = []
    lines.append(f"📊 {date} 收盘复盘")
    lines.append("━━━━━━━━━━━━━━━━━━━━━")
    
    lines.append("")
    lines.append("📈 大盘")
    lines.append(market_summary)
    
    lines.append("")
    lines.append("📈 股票池")
    lines.append(stocks)
    
    if alerts:
        lines.append("")
        lines.append("⚠️ 预警")
        lines.append(alerts)
    
    if operations:
        lines.append("")
        lines.append("💡 明日关注")
        lines.append(operations)
    
    lines.append("")
    lines.append("━━━━━━━━━━━━━━━━━━━━━")
    
    return "\n".join(lines)

def format_premarket_brief(
    date: str,
    market_summary: str,
    stocks: str,
    news: Optional[str] = None
) -> str:
    """格式化盘前简报"""
    lines = []
    lines.append(f"📅 {date} 盘前简报")
    lines.append("━━━━━━━━━━━━━━━━━━━━━")
    
    lines.append("")
    lines.append("🌍 宏观")
    lines.append(market_summary)
    
    if news:
        lines.append("")
        lines.append("📰 新闻")
        lines.append(news)
    
    lines.append("")
    lines.append("📈 股票池")
    lines.append(stocks)
    
    lines.append("")
    lines.append("━━━━━━━━━━━━━━━━━━━━━")
    
    return "\n".join(lines)

# 兼容旧函数
def format_intraday_message(
    time: str,
    stocks: List[Dict[str, Any]],
    alerts: Optional[List[str]] = None,
    next_check: Optional[str] = None
) -> str:
    """兼容旧接口"""
    return format_intraday_compact(time, stocks, alerts, next_check)
