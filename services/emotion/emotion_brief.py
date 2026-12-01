"""
情绪简报生成器
生成包含情绪分析的盘前简报
"""
import logging
from typing import Dict, Any
from datetime import datetime

from core.emotion_integrator import get_current_market_emotion
from services.emotion.emotion_selector import get_emotion_trading_advice

logger = logging.getLogger(__name__)


def format_emotion_for_report(emotion_data: Dict[str, Any]) -> str:
    """格式化情绪数据为简报文本"""
    score = emotion_data.get('market_emotion', 50)
    label = emotion_data.get('emotion_label', '中性')
    trend = emotion_data.get('emotion_trend', 'flat')
    extreme = emotion_data.get('extreme_signal')
    
    # 情绪图标
    if extreme == 'panic' or score < 25:
        icon = "😱"
    elif score < 40:
        icon = "😰"
    elif score > 80 or extreme == 'greed':
        icon = "🤩"
    elif score > 65:
        icon = "😊"
    else:
        icon = "😐"
    
    # 趋势箭头
    if trend == 'up':
        trend_icon = "↗️"
    elif trend == 'down':
        trend_icon = "↘️"
    else:
        trend_icon = "➡️"
    
    lines = [
        f"{icon} 市场情绪: {label} ({score}/100) {trend_icon}",
    ]
    
    if extreme:
        if extreme == 'panic':
            lines.append("⚠️ 极端信号: 市场恐慌，可能是底部区域")
        elif extreme == 'greed':
            lines.append("⚠️ 极端信号: 市场贪婪，注意风险")
    
    # 添加新闻统计
    news_count = emotion_data.get('news_count', 0)
    if news_count > 0:
        lines.append(f"📰 基于 {news_count} 条新闻分析")
    
    return "\n".join(lines)


def get_emotion_brief() -> str:
    """获取情绪简报（用于盘前简报）"""
    try:
        emotion_data = get_current_market_emotion()
        advice = get_emotion_trading_advice()
        
        lines = [
            "📊 市场情绪",
            "━━━━━━━━━━━━━━━━━━━━━",
            format_emotion_for_report(emotion_data),
            "",
            f"💡 情绪建议: {advice.get('advice')}",
            f"📍 建议仓位: {advice.get('position_suggestion')}",
        ]
        
        # 推荐策略
        suggested = advice.get('suggested_strategies', [])
        if suggested:
            lines.append(f"✅ 推荐策略: {', '.join(suggested[:3])}")
        
        # 回避策略
        avoid = advice.get('avoid_strategies', [])
        if avoid:
            lines.append(f"❌ 回避策略: {', '.join(avoid[:2])}")
        
        return "\n".join(lines)
        
    except Exception as e:
        logger.error(f"生成情绪简报失败: {e}")
        return "📊 市场情绪\n━━━━━━━━━━━━━━━━━━━━━\n情绪数据暂不可用"


def get_emotion_alert() -> str:
    """获取情绪预警（当情绪极端时）"""
    try:
        emotion_data = get_current_market_emotion()
        extreme = emotion_data.get('extreme_signal')
        
        if not extreme:
            return None
        
        score = emotion_data.get('market_emotion', 50)
        label = emotion_data.get('emotion_label')
        
        if extreme == 'panic':
            return f"""
🚨 情绪极端预警 - 市场恐慌
━━━━━━━━━━━━━━━━━━━━━
情绪指数: {score}/100 ({label})

💡 建议:
• 可能是底部区域，可考虑逐步建仓
• 优先超跌反弹、主力吸筹策略
• 避免追高，关注被错杀的价值股
"""
        elif extreme == 'greed':
            return f"""
⚠️ 情绪极端预警 - 市场贪婪
━━━━━━━━━━━━━━━━━━━━━
情绪指数: {score}/100 ({label})

💡 建议:
• 注意风险，适当减仓锁定利润
• 避免追高，警惕回调风险
• 关注止盈机会
"""
        
        return None
        
    except Exception as e:
        logger.error(f"生成情绪预警失败: {e}")
        return None