"""
心跳消息格式化器 — 从 heartbeat_tasks.py 提取的消息拼装逻辑

职责：把原始数据变成推送给用户的文本/卡片
不负责：数据获取、业务判断、推送时机
"""

import logging
from datetime import datetime
from typing import List, Dict, Optional

logger = logging.getLogger('heartbeat.formatter')


def classify_alert(pct: float) -> Optional[Dict[str, str]]:
    """
    根据涨跌幅分类预警类型
    
    Returns:
        {'type': str, 'reason': str, 'suggestion': str} or None (不推送)
    """
    if pct >= 5:
        return {
            'type': '大涨',
            'reason': '涨得太猛了，注意风险',
            'suggestion': '别追，等回调再看',
        }
    elif pct >= 2:
        return {
            'type': '异动',
            'reason': '走得不错，有资金关注',
            'suggestion': '可以继续观察，不急',
        }
    elif pct <= -5:
        return {
            'type': '大跌',
            'reason': '跌得有点多，注意风险',
            'suggestion': '先别补仓，等企稳',
        }
    elif pct <= -2:
        return {
            'type': '回调',
            'reason': '正常回调，别慌',
            'suggestion': '持仓的再等等，没买的等更低',
        }
    return None


def format_market_summary(alerts: List[Dict]) -> Optional[str]:
    """
    生成盘中快讯汇总文本
    
    Args:
        alerts: [{'name': str, 'code': str, 'pct': float, 'price': float, ...}, ...]
    
    Returns:
        格式化后的文本，无重要异动返回 None
    """
    important = [a for a in alerts if abs(a.get('pct', 0)) >= 2]
    if not important:
        return None
    
    time_str = datetime.now().strftime('%H:%M')
    lines = [f"📱 {time_str} 盘中快讯", ""]
    
    # 大涨的 (≥5%)
    big_surge = [a for a in alerts if a.get('pct', 0) >= 5]
    if big_surge:
        lines.append("🔥 涨疯了：")
        for a in big_surge:
            lines.append(f"  {a['name']} +{a['pct']:.1f}%")
        lines.append("涨太猛，别追 👀")
        lines.append("")
    
    # 小涨的 (2%~5%)
    small_surge = [a for a in alerts if 2 <= a.get('pct', 0) < 5]
    if small_surge:
        lines.append("📈 还不错：")
        for a in small_surge:
            lines.append(f"  {a['name']} +{a['pct']:.1f}%")
        lines.append("")
    
    # 下跌的 (≤-2%)
    decline = [a for a in alerts if a.get('pct', 0) <= -2]
    if decline:
        lines.append("📉 在跌的：")
        for a in decline:
            lines.append(f"  {a['name']} {a['pct']:.1f}%")
        lines.append("")
    
    # 操作建议
    if big_surge:
        lines.append("")
        lines.append("⚠️ 有股票涨疯了，追高风险大，再等等")
    
    return "\n".join(lines)


def format_market_alert_card(alert: Dict) -> Optional[Dict]:
    """
    生成单只股票的预警卡片
    
    Args:
        alert: {'name': str, 'code': str, 'price': float, 'pct': float, ...}
    
    Returns:
        飞书卡片字典 or None
    """
    from core.feishu_formatter_chat import format_alert_chat
    
    classification = classify_alert(alert['pct'])
    if classification is None:
        return None
    
    return format_alert_chat(
        stock_name=alert['name'],
        stock_code=alert['code'],
        current_price=alert['price'],
        change_pct=alert['pct'],
        alert_type=classification['type'],
        reason=classification['reason'],
        建议=classification['suggestion'],
    )


def build_alert_dict(code: str, name: str, price: float, pct: float, 
                     alert_pct: float = 0) -> Dict:
    """构建标准的预警数据字典"""
    return {
        'code': code,
        'name': name,
        'price': price,
        'pct': pct,
        'alert_pct': alert_pct,
        'trend': '📈' if pct > 0 else '📉',
    }


def format_premarket_briefing(global_macro: Dict, news_items: List[Dict],
                               holdings_summary: Dict, watchlist_signals: Dict) -> str:
    """
    生成盘前简报文本
    
    Args:
        global_macro: 全球宏观行情
        news_items: 高影响新闻列表
        holdings_summary: 持仓汇总
        watchlist_signals: 监控池信号
    
    Returns:
        格式化后的盘前简报
    """
    lines = []
    date_str = datetime.now().strftime('%Y-%m-%d')
    lines.append(f"🌅 {date_str} 盘前简报")
    lines.append("━" * 20)
    
    # 全球宏观
    if global_macro:
        lines.append("")
        lines.append("🌍 全球宏观")
        for key, val in global_macro.items():
            if val:
                lines.append(f"  {key}: {val}")
    
    # 重大新闻
    if news_items:
        lines.append("")
        lines.append(f"📰 重大新闻 ({len(news_items)}条)")
        for item in news_items[:5]:
            title = item.get('title', '')[:60]
            score = item.get('impact_score', 0)
            lines.append(f"  [{score}分] {title}")
    
    # 持仓状态
    if holdings_summary and holdings_summary.get('stock_count', 0) > 0:
        lines.append("")
        lines.append(f"💼 当前持仓 ({holdings_summary['stock_count']}只)")
        for h in holdings_summary.get('holdings', []):
            lines.append(f"  {h['name']}: {h['shares']}股 成本{h['cost_price']}")
    
    # 监控池信号
    if watchlist_signals:
        strong = watchlist_signals.get('strong_buy', [])
        watch = watchlist_signals.get('watch', [])
        if strong:
            lines.append("")
            lines.append(f"⭐ 建仓信号 ({len(strong)}只)")
            for s in strong:
                lines.append(f"  {s['name']}({s['code']}) 评分{s['score']}")
                if s.get('reasons'):
                    lines.append(f"    {'; '.join(s['reasons'][:2])}")
        if watch:
            lines.append("")
            lines.append(f"👀 关注 ({len(watch)}只)")
            for s in watch[:3]:
                lines.append(f"  {s['name']}({s['code']}) 评分{s['score']}")
    
    lines.append("")
    lines.append("━" * 20)
    
    return "\n".join(lines)
