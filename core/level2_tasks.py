# -*- coding: utf-8 -*-
"""
Level-2 心跳任务整合
将Level-2监控整合到现有心跳任务中
"""
import logging
import datetime
from typing import Dict, List, Optional

from core.stock_picker import run_stock_picking_with_l2, format_l2_enhanced_picks, filter_picks_by_l2
from services.level2 import Level2StockValidator, L2ValidationStatus

logger = logging.getLogger(__name__)

# 全局Level-2验证器（单例）
_l2_validator: Optional[Level2StockValidator] = None


def get_l2_validator() -> Optional[Level2StockValidator]:
    """获取Level-2验证器"""
    global _l2_validator
    if _l2_validator is None:
        try:
            _l2_validator = Level2StockValidator(
                inflow_threshold=500,
                big_order_threshold=100,
                validation_window=30
            )
            logger.info("Level-2验证器初始化成功")
        except Exception as e:
            logger.error(f"Level-2验证器初始化失败: {e}")
            _l2_validator = False
    return _l2_validator if _l2_validator is not False else None


def task_level2_stock_picking():
    """
    Level-2增强选股任务
    在收盘后执行，为选股结果添加资金流向验证
    """
    logger.info("执行Level-2增强选股...")
    
    try:
        # 执行选股（含Level-2验证）
        enhanced = run_stock_picking_with_l2()
        
        # 格式化输出
        report = format_l2_enhanced_picks(enhanced)
        
        logger.info("\n" + report)
        
        # 过滤出建议买入的股票
        filtered = filter_picks_by_l2(enhanced, min_status='中性观望')
        
        # 统计
        total = sum(len(v) for v in enhanced.values())
        passed = sum(len(v) for v in filtered.values())
        
        logger.info(f"选股完成: 共{total}只，通过Level-2验证{passed}只")
        
        return {
            'enhanced': enhanced,
            'filtered': filtered,
            'report': report
        }
        
    except Exception as e:
        logger.error(f"Level-2选股任务失败: {e}")
        return None


def task_level2_position_monitor(holdings: List[str]):
    """
    Level-2持仓监控任务
    监控持仓股的资金流向，发现异常时预警
    
    Args:
        holdings: 持仓股票代码列表
    """
    logger.info(f"执行Level-2持仓监控: {holdings}")
    
    validator = get_l2_validator()
    if validator is None:
        logger.warning("Level-2验证器不可用，跳过持仓监控")
        return
    
    alerts = []
    
    for code in holdings:
        try:
            result = validator.validate_stock(code)
            
            # 预警条件：建议回避或大幅流出
            if result.status == L2ValidationStatus.AVOID:
                alerts.append({
                    'code': code,
                    'alert_type': 'level2_outflow',
                    'message': f"{code} Level-2资金大幅流出{result.net_inflow:.0f}万，建议减仓",
                    'data': result.to_dict()
                })
                logger.warning(f"🚨 {code} 资金异常: 流出{abs(result.net_inflow):.0f}万")
                
            elif result.status == L2ValidationStatus.CAUTION and result.net_inflow < -300:
                alerts.append({
                    'code': code,
                    'alert_type': 'level2_caution',
                    'message': f"{code} Level-2资金流出{abs(result.net_inflow):.0f}万，谨慎观望",
                    'data': result.to_dict()
                })
                logger.warning(f"⚠️ {code} 资金警示: 流出{abs(result.net_inflow):.0f}万")
                
        except Exception as e:
            logger.error(f"持仓监控失败 {code}: {e}")
    
    if alerts:
        logger.info(f"Level-2持仓预警: {len(alerts)}条")
        # TODO: 推送到飞书
    
    return alerts


def task_level2_entry_timing(candidates: List[str]) -> Dict[str, any]:
    """
    Level-2建仓时机判断
    对候选股票进行实时监控，判断最佳建仓时机
    
    Args:
        candidates: 候选股票代码列表
        
    Returns:
        {'ready': [可建仓股票], 'wait': [需等待股票]}
    """
    logger.info(f"执行Level-2建仓时机判断: {candidates}")
    
    validator = get_l2_validator()
    if validator is None:
        logger.warning("Level-2验证器不可用")
        return {'ready': [], 'wait': [
            {'code': code, 'reason': 'Level-2 验证器不可用', 'net_inflow': None}
            for code in candidates
        ]}
    
    ready = []
    wait = []
    
    for code in candidates:
        try:
            result = validator.validate_stock(code)
            
            # 建仓条件：强烈建议或建议买入
            if result.net_inflow is not None and result.status in [L2ValidationStatus.STRONG_BUY, L2ValidationStatus.BUY]:
                ready.append({
                    'code': code,
                    'reason': result.status.value,
                    'net_inflow': result.net_inflow,
                    'big_buy': result.big_buy_count
                })
                logger.info(f"✅ {code} 可建仓: {result.status.value}, 流入{result.net_inflow:.0f}万")
            else:
                wait.append({
                    'code': code,
                    'reason': result.status.value,
                    'net_inflow': result.net_inflow
                })
                logger.info(f"⏳ {code} 等待: {result.status.value}")
                
        except Exception as e:
            logger.error(f"建仓时机判断失败 {code}: {e}")
            wait.append({'code': code, 'reason': 'Level-2 验证失败', 'net_inflow': None})
    
    logger.info(f"建仓时机: {len(ready)}只可建仓, {len(wait)}只需等待")
    
    return {'ready': ready, 'wait': wait}


# 便捷的统一调用接口
def run_level2_analysis(analysis_type: str, **kwargs):
    """
    运行Level-2分析
    
    Args:
        analysis_type: 分析类型 ('picking', 'position', 'entry')
        **kwargs: 其他参数
    """
    if analysis_type == 'picking':
        return task_level2_stock_picking()
    elif analysis_type == 'position':
        return task_level2_position_monitor(kwargs.get('holdings', []))
    elif analysis_type == 'entry':
        return task_level2_entry_timing(kwargs.get('candidates', []))
    else:
        logger.error(f"未知的Level-2分析类型: {analysis_type}")
        return None
