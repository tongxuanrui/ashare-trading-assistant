# -*- coding: utf-8 -*-
"""
Level-2 选股增强模块
为现有选股策略提供资金流向验证
"""
import datetime
import math
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass
from enum import Enum

# 导入Level-2模块
from services.level2.monitor import FundFlow, FundFlowMonitor, BigOrderMonitor, _current_day_time, _now


class L2ValidationStatus(Enum):
    """Level-2验证状态"""
    INSUFFICIENT_DATA = "数据不足"
    STRONG_BUY = "强烈建议"      # 资金大幅流入
    BUY = "建议买入"            # 资金流入
    NEUTRAL = "中性观望"        # 资金平衡
    CAUTION = "谨慎观望"        # 资金流出
    AVOID = "建议回避"          # 资金大幅流出


@dataclass
class L2ValidationResult:
    """Level-2验证结果"""
    code: str
    status: L2ValidationStatus
    net_inflow: Optional[float]    # 净流入（万元）
    big_buy_count: Optional[int]   # 大单买入次数
    big_sell_count: Optional[int]  # 大单卖出次数
    validation_time: datetime.datetime
    
    def to_dict(self) -> Dict:
        return {
            'code': self.code,
            'status': self.status.value,
            'net_inflow': self.net_inflow,
            'big_buy_count': self.big_buy_count,
            'big_sell_count': self.big_sell_count,
            'validation_time': self.validation_time.isoformat()
        }


class Level2StockValidator:
    """Level-2选股验证器"""
    
    def __init__(self, 
                 inflow_threshold: float = 500,      # 净流入阈值（万元）
                 big_order_threshold: float = 100,    # 大单阈值（万元）
                 validation_window: int = 30):        # 验证时间窗口（分钟）
        """
        初始化验证器
        
        Args:
            inflow_threshold: 净流入阈值，超过视为资金流入
            big_order_threshold: 大单金额阈值
            validation_window: 资金流与大单统计最近一次更新的最长有效期（分钟）
        """
        self.inflow_threshold = inflow_threshold
        self.big_order_threshold = big_order_threshold
        self.validation_window = validation_window
        
        # 资金流向监控器（复用Level-2模块）
        self.fund_monitor = FundFlowMonitor()
        self.big_order_monitor = BigOrderMonitor(
            amount_threshold=big_order_threshold
        )
        
    def validate_stock(self, code: str,
                       fund_flow_data: FundFlow | Dict | None = None) -> L2ValidationResult:
        """
        验证单只股票的资金流向
        
        Args:
            code: 股票代码
            fund_flow_data: 可选。传入 FundFlow 或含 net_amount（万元）、
                big_buy_count 和 big_sell_count 的同一时点快照。
            
        Returns:
            L2ValidationResult: 验证结果
        """
        # 两个监控器都在内存里。每次读取最新值，以免断流或恢复后复用旧结论。
        now = _now()

        def missing():
            return L2ValidationResult(code, L2ValidationStatus.INSUFFICIENT_DATA, None, None, None, now)

        if not isinstance(code, str) or not code.strip():
            return missing()
        flow = self.fund_monitor.get_flow(code) if fund_flow_data is None else fund_flow_data
        if isinstance(flow, dict):
            if flow.get('code', code) != code:
                return missing()
            updates = (flow.get('last_update', flow.get('timestamp', now)),)
            net_inflow = flow.get('net_amount')
            stats = flow
        elif isinstance(flow, FundFlow):
            amounts = (flow.buy_amount, flow.sell_amount)
            if flow.code != code or any(type(n) not in (int, float) or n < 0 for n in amounts):
                return missing()
            if not any(amounts) or not self.big_order_monitor.matches(flow):
                return missing()
            updates = (flow.last_update, self.big_order_monitor.last_updates.get(code))
            net_inflow = flow.net_amount
            stats = self.big_order_monitor.get_stats(code)
        else:
            return missing()

        for updated in updates:
            updated = _current_day_time(updated, now)
            if updated is None or not (now - updated).total_seconds() <= self.validation_window * 60:
                return missing()
        try:
            if type(net_inflow) not in (int, float) or not math.isfinite(net_inflow):
                return missing()
        except OverflowError:
            return missing()
        if not stats:
            return missing()
        big_buy = stats.get('big_buy_count')
        big_sell = stats.get('big_sell_count')
        if any(type(n) is not int or n < 0 for n in (big_buy, big_sell)):
            return missing()
        status = self._determine_status(net_inflow, big_buy, big_sell)
        return L2ValidationResult(code, status, net_inflow, big_buy, big_sell, now)
    
    def _determine_status(self, net_inflow: float, 
                         big_buy: int, big_sell: int) -> L2ValidationStatus:
        """根据资金流向判断状态"""
        # 强烈建议：大幅净流入 + 大单买入明显
        if net_inflow >= self.inflow_threshold * 2 and big_buy > big_sell * 2:
            return L2ValidationStatus.STRONG_BUY
        
        # 建议买入：净流入 + 大单买入占优
        if net_inflow >= self.inflow_threshold and big_buy >= big_sell:
            return L2ValidationStatus.BUY
        
        # 建议回避：大幅净流出 + 大单卖出明显
        if net_inflow <= -self.inflow_threshold * 2 and big_sell > big_buy * 2:
            return L2ValidationStatus.AVOID
        
        # 谨慎观望：净流出或大单卖出占优
        if net_inflow <= -self.inflow_threshold or big_sell > big_buy:
            return L2ValidationStatus.CAUTION
        
        # 中性
        return L2ValidationStatus.NEUTRAL
    
    def validate_stocks(self, codes: List[str]) -> Dict[str, L2ValidationResult]:
        """批量验证多只股票"""
        results = {}
        for code in codes:
            results[code] = self.validate_stock(code)
        return results
    
    def filter_by_level2(self, codes: List[str], 
                        min_status: L2ValidationStatus = L2ValidationStatus.NEUTRAL
                        ) -> List[str]:
        """
        根据Level-2验证过滤股票
        
        Args:
            codes: 候选股票列表
            min_status: 最低接受的状态（默认中性及以上）
            
        Returns:
            通过验证的股票代码列表
        """
        status_priority = {
            L2ValidationStatus.STRONG_BUY: 5,
            L2ValidationStatus.BUY: 4,
            L2ValidationStatus.NEUTRAL: 3,
            L2ValidationStatus.CAUTION: 2,
            L2ValidationStatus.AVOID: 1
        }
        
        min_priority = status_priority.get(min_status, 3)
        
        filtered = []
        for code in codes:
            result = self.validate_stock(code)
            if status_priority.get(result.status, 0) >= min_priority:
                filtered.append(code)
        
        return filtered
    
    def get_recommendation(self, code: str) -> str:
        """获取股票推荐建议文本"""
        result = self.validate_stock(code)
        if result.status is L2ValidationStatus.INSUFFICIENT_DATA:
            return "[数据不足] 请核对逐笔成交和大单统计"
        
        emoji_map = {
            L2ValidationStatus.STRONG_BUY: "🔥",
            L2ValidationStatus.BUY: "✅",
            L2ValidationStatus.NEUTRAL: "➡️",
            L2ValidationStatus.CAUTION: "⚠️",
            L2ValidationStatus.AVOID: "❌"
        }
        
        emoji = emoji_map.get(result.status, "")
        direction = "流入" if result.net_inflow > 0 else "流出" if result.net_inflow < 0 else "净额"
        
        return (f"{emoji} [{result.status.value}] "
                f"资金{direction}{abs(result.net_inflow):.0f}万 "
                f"(大单买{result.big_buy_count}/卖{result.big_sell_count})")


def enhance_stock_picks_with_l2(picks: Dict[str, List[str]], 
                                 validator: Optional[Level2StockValidator] = None
                                 ) -> Dict[str, List[Tuple[str, L2ValidationResult]]]:
    """
    为选股结果添加Level-2验证
    
    Args:
        picks: 选股结果 {策略名: [股票代码列表]}
        validator: Level-2验证器（可选，默认创建新实例）
        
    Returns:
        {策略名: [(股票代码, 验证结果), ...]}
    """
    if validator is None:
        validator = Level2StockValidator()
    
    enhanced = {}
    
    for strategy, codes in picks.items():
        enhanced[strategy] = []
        for code in codes:
            result = validator.validate_stock(code)
            enhanced[strategy].append((code, result))
    
    return enhanced


def format_l2_enhanced_picks(enhanced_picks: Dict[str, List[Tuple[str, L2ValidationResult]]]) -> str:
    """格式化带Level-2验证的选股结果"""
    lines = []
    lines.append(f"📊 {datetime.datetime.now().strftime('%Y-%m-%d')} Level-2增强选股结果")
    lines.append("━" * 50)
    
    for strategy, stocks in enhanced_picks.items():
        if stocks:
            lines.append(f"\n【{strategy}】")
            for code, result in stocks:
                if result is None or result.status is L2ValidationStatus.INSUFFICIENT_DATA:
                    lines.append(f"  • {code} [数据不足]")
                    continue
                recommendation = result.status.value
                inflow_str = f"{result.net_inflow:+.0f}万"
                lines.append(f"  • {code} [{recommendation}] 资金{inflow_str}")
    
    return "\n".join(lines)
