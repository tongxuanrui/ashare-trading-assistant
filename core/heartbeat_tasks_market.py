"""
市场自适应任务

集成到心跳任务中，实现：
1. 盘前简报显示市场状态和策略调整
2. 选股时动态应用权重
3. 根据市场状态调整操作建议
"""
import logging
from typing import Dict, Optional
from datetime import datetime

from core.market_adaptive import analyze_market
from core.market_state import get_detector
from core.feishu_bot import send_text_message

logger = logging.getLogger(__name__)


def task_market_state_analysis() -> Dict:
    """
    市场状态分析任务
    
    在盘前简报时执行，输出市场状态判断和策略调整建议
    
    Returns:
        分析结果字典
    """
    try:
        logger.info("执行市场状态分析任务...")
        
        # 执行完整分析
        result = analyze_market()
        
        # 记录到日志
        if result["market_state"] == "unknown":
            raise ValueError("行情不足，无法判断市场状态")
        logger.info(f"市场状态: {result['state_name']}, 规则评分: {result['confidence']:.2f}")
        logger.info(f"有效策略: {len(result['active_strategies'])}个")
        
        return {
            'success': True,
            'state': result['market_state'],
            'state_name': result['state_name'],
            'confidence': result['confidence'],
            'active_strategies': result['active_strategies'],
            'suggestions': result['suggestions']
        }
        
    except Exception as e:
        logger.error(f"市场状态分析任务失败: {e}")
        return {
            'success': False,
            'error': str(e),
            'state': 'unknown',
            'state_name': '分析失败'
        }


def task_premarket_adaptive_briefing() -> str:
    """
    盘前自适应简报任务
    
    生成包含市场状态判断的盘前简报
    
    Returns:
        格式化简报文本
    """
    try:
        from core.market_adaptive import get_premarket_adaptive_report
        
        report = get_premarket_adaptive_report()
        
        if send_text_message(report, group='caizhaojinbao'):
            logger.info("盘前自适应简报已提交通知服务")
        else:
            logger.warning("盘前自适应简报未能提交通知服务")
        return report
        
    except Exception as e:
        logger.error(f"盘前自适应简报任务失败: {e}")
        error_msg = "🎯 市场状态分析：数据获取失败"
        send_text_message(error_msg, group='caizhaojinbao')
        return error_msg


def get_weighted_stock_picker_strategies() -> Dict[str, float]:
    """
    获取加权后的选股策略权重
    
    在选股时调用，根据当前市场状态动态调整策略权重
    
    Returns:
        {策略名: 权重}
    """
    try:
        result = analyze_market()
        return result['adjusted_weights'] if result['market_state'] != 'unknown' else {}
    except Exception as e:
        logger.error(f"获取加权策略失败: {e}")
        return {}


def should_execute_strategy(strategy_name: str, 
                           market_state: Optional[str] = None) -> bool:
    """
    判断是否应该执行某个策略
    
    Args:
        strategy_name: 策略名称
        market_state: 市场状态（可选，不传则自动获取）
    
    Returns:
        是否应该执行
    """
    try:
        if market_state is None:
            weights = get_weighted_stock_picker_strategies()
        else:
            from core.strategy_adjuster import adjust_strategy_weights
            # 调用方只传入有效状态时保留原有的固定规则评分。
            weights = adjust_strategy_weights(market_state, 0.7)
        
        # 权重大于0.5才执行
        return weights.get(strategy_name, 0) >= 0.5
        
    except Exception as e:
        logger.error(f"策略执行判断失败: {e}")
        return False


def get_market_adaptive_suggestion() -> str:
    """
    获取市场自适应操作建议
    
    在给出买卖建议时调用，根据市场状态调整建议强度
    
    Returns:
        操作建议文本
    """
    try:
        result = analyze_market()
        suggestions = result['suggestions']
        
        notes = suggestions['notes']
        return "\n".join(notes)
        
    except Exception as e:
        logger.error(f"获取自适应建议失败: {e}")
        return "⚠️ 市场状态分析失败，建议谨慎操作"


# ========== 盘中实时监控（2026-04-19 新增）==========

# 记录上一次市场状态，用于检测突变
_last_market_state = None
_last_state_change_time = None
_state_alert_sent_today = set()  # 今日已发送的预警，避免重复


def task_intraday_market_check(force_check: bool = False) -> Dict:
    """
    盘中市场状态监控任务
    
    每次心跳时检查（15分钟），如果市场状态突变，立即预警
    
    Args:
        force_check: 强制检查（忽略缓存）
    
    Returns:
        检查结果
    """
    global _last_market_state, _last_state_change_time, _state_alert_sent_today
    
    try:
        # 执行市场分析
        result = analyze_market(force_refresh=force_check)
        current_state = result['market_state']
        if current_state == 'unknown':
            raise ValueError("行情不足，保留上一次有效状态")
        confidence = result['confidence']
        
        # 首次运行，只记录状态
        if _last_market_state is None:
            _last_market_state = current_state
            _last_state_change_time = datetime.now()
            logger.info(f"盘中监控初始化，当前状态: {result['state_name']}")
            return {
                'success': True,
                'state': current_state,
                'state_changed': False,
                'alert_sent': False
            }
        
        # 检查状态是否变化
        state_changed = (current_state != _last_market_state)
        
        if state_changed:
            # 状态突变！
            old_state = _last_market_state
            old_state_name = get_detector().STATES.get(old_state, old_state)
            new_state_name = result['state_name']
            
            logger.warning(f"市场状态突变: {old_state_name} → {new_state_name}")
            
            # 更新记录
            _last_market_state = current_state
            _last_state_change_time = datetime.now()
            
            # 发送预警（每个状态每天只预警一次）
            alert_key = f"{current_state}_{datetime.now().strftime('%Y%m%d')}"
            alert_sent = False
            
            if alert_key not in _state_alert_sent_today:
                alert_msg = format_state_change_alert(
                    old_state_name, 
                    new_state_name, 
                    confidence,
                    result['suggestions']
                )
                alert_sent = bool(send_text_message(alert_msg, group='caizhaojinbao'))
                if alert_sent:
                    _state_alert_sent_today.add(alert_key)
                    logger.info(f"市场状态突变预警已提交: {new_state_name}")
            
            return {
                'success': True,
                'state': current_state,
                'state_changed': True,
                'old_state': old_state,
                'new_state': current_state,
                'alert_sent': alert_sent
            }
        
        # 状态未变，但检查是否需要重复提醒（极端状态每30分钟提醒一次）
        reminder_sent = False
        if current_state in ['panic', 'euphoria']:
            elapsed = (datetime.now() - _last_state_change_time).total_seconds()
            if elapsed > 1800:  # 30分钟
                reminder_key = f"{current_state}_reminder_{datetime.now().strftime('%Y%m%d_%H')}"
                if reminder_key not in _state_alert_sent_today:
                    reminder_msg = format_extreme_state_reminder(result)
                    reminder_sent = bool(send_text_message(reminder_msg, group='caizhaojinbao'))
                    if reminder_sent:
                        _state_alert_sent_today.add(reminder_key)
                        logger.info(f"极端状态提醒已提交: {result['state_name']}")
        
        return {
            'success': True,
            'state': current_state,
            'state_changed': False,
            'alert_sent': reminder_sent
        }
        
    except Exception as e:
        logger.error(f"盘中市场监控失败: {e}")
        return {
            'success': False,
            'error': str(e),
            'state': 'unknown'
        }


def format_state_change_alert(old_state: str, new_state: str, 
                               confidence: float, suggestions: Dict) -> str:
    """格式化状态突变预警"""
    
    # 根据新状态选择图标
    icons = {
        'panic': '🚨',
        'euphoria': '🔥',
        'trend_up': '📈',
        'trend_down': '📉',
        'reversal': '⚠️',
        'consolidation': '🔄'
    }
    icon = icons.get(new_state, '⚡')
    
    report = f"""
{icon} 市场状态突变预警
━━━━━━━━━━━━━━━━━━━━━
状态变化: {old_state} → {new_state}
规则评分: {confidence:.2f} / 1

【操作建议】
"""
    for note in suggestions.get('notes', [])[:3]:
        report += f"{note}\n"
    
    report += "━━━━━━━━━━━━━━━━━━━━━"
    return report


def format_extreme_state_reminder(result: Dict) -> str:
    """格式化极端状态提醒"""
    state = result['market_state']
    state_name = result['state_name']
    
    if state == 'panic':
        return f"""
🚨 市场持续恐慌
━━━━━━━━━━━━━━━━━━━━━
状态: {state_name}（已持续30分钟+）

【策略提醒】
• 超跌反弹策略权重: {result['adjusted_weights'].get('mean_reversion', 0):.2f}
• 放量突破策略权重: {result['adjusted_weights'].get('breakout_volume', 0):.2f}
• 建议: 控制仓位，关注错杀机会
━━━━━━━━━━━━━━━━━━━━━
"""
    elif state == 'euphoria':
        return f"""
🔥 市场持续狂热
━━━━━━━━━━━━━━━━━━━━━
状态: {state_name}（已持续30分钟+）

【策略提醒】
• 板块动量策略权重: {result['adjusted_weights'].get('sector_momentum', 0):.2f}
• 超跌反弹策略权重: {result['adjusted_weights'].get('mean_reversion', 0):.2f}
• 建议: 设置移动止盈，避免追高
━━━━━━━━━━━━━━━━━━━━━
"""
    return ""


def reset_daily_alerts():
    """
    重置每日预警记录
    在每天开盘前调用（9:00）
    """
    global _state_alert_sent_today, _last_market_state, _last_state_change_time
    _state_alert_sent_today.clear()
    _last_market_state = None
    _last_state_change_time = None
    logger.info("每日市场状态预警已重置")


def get_market_monitor_status() -> Dict:
    """
    获取市场监控状态（用于调试）
    """
    return {
        'last_state': _last_market_state,
        'last_change': _last_state_change_time.isoformat() if _last_state_change_time else None,
        'alerts_sent_today': len(_state_alert_sent_today),
        'alert_keys': list(_state_alert_sent_today)
    }


# 用于HEARTBEAT.md的调用示例
"""
## 盘前简报任务更新

### 9:00-9:25 盘前简报

```python
def task_premarket_briefing():
    # 原有内容...
    
    # 新增：市场状态分析
    from core.heartbeat_tasks_market import task_market_state_analysis
    market_result = task_market_state_analysis()
    
    # 新增：自适应简报
    from core.heartbeat_tasks_market import task_premarket_adaptive_briefing
    task_premarket_adaptive_briefing()
```

## 选股任务更新

```python
def task_stock_picking():
    # 获取加权策略
    from core.heartbeat_tasks_market import get_weighted_stock_picker_strategies
    weights = get_weighted_stock_picker_strategies()
    
    # 只使用权重大于0.5的策略
    active_strategies = [s for s, w in weights.items() if w >= 0.5]
    
    # 执行选股...
```

## 给出建议时

```python
def give_advice(stock_code, action):
    # 原有分析...
    
    # 新增：市场自适应建议
    from core.heartbeat_tasks_market import get_market_adaptive_suggestion
    adaptive_note = get_market_adaptive_suggestion()
    
    # 合并到建议中...
```
"""
