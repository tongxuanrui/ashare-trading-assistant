# -*- coding: utf-8 -*-
"""
Level-2 监控器
大单监控、资金流向统计
"""
import logging
import datetime
import math
from typing import Dict, List, Callable, Optional
from collections import defaultdict
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


def _valid_trade(data: Dict) -> bool:
    if not isinstance(data.get('code'), str) or not data['code'].strip():
        return False
    return data.get('bs_flag') in ('B', 'S') and all(
        type(value) in (int, float) and value > 0 and math.isfinite(value)
        for value in (data.get('price'), data.get('volume'))
    )


@dataclass
class FundFlow:
    """资金流向统计"""
    code: str
    buy_amount: float = 0  # 买入金额（万元）
    sell_amount: float = 0  # 卖出金额（万元）
    buy_volume: int = 0  # 买入股数
    sell_volume: int = 0  # 卖出股数
    big_buy_amount: float = 0  # 大单买入
    big_sell_amount: float = 0  # 大单卖出
    last_update: datetime.datetime = field(default_factory=datetime.datetime.now)
    
    @property
    def net_amount(self) -> float:
        """净流入（万元）"""
        return self.buy_amount - self.sell_amount
    
    @property
    def net_volume(self) -> int:
        """净买入股数"""
        return self.buy_volume - self.sell_volume
    
    def __str__(self):
        return f"{self.code}: 净流入 {self.net_amount:+.2f}万 (买{self.buy_amount:.2f}/卖{self.sell_amount:.2f})"


class BigOrderMonitor:
    """大单监控器"""
    
    def __init__(self, 
                 amount_threshold: float = 100,  # 大单阈值（万元）
                 volume_threshold: int = 10000,  # 大单阈值（股数）
                 alert_callback: Optional[Callable] = None):
        """
        初始化大单监控
        
        Args:
            amount_threshold: 金额阈值（万元）
            volume_threshold: 股数阈值
            alert_callback: 预警回调函数
        """
        self.amount_threshold = amount_threshold
        self.volume_threshold = volume_threshold
        self.alert_callback = alert_callback
        
        # 统计信息
        self.big_orders: List[Dict] = []
        self.last_updates: Dict[str, datetime.datetime] = {}
        self.daily_stats: Dict[str, Dict] = defaultdict(lambda: {
            'big_buy_count': 0,
            'big_sell_count': 0,
            'big_buy_amount': 0,
            'big_sell_amount': 0
        })
    
    def on_trans(self, data: Dict):
        """处理逐笔成交数据"""
        if not _valid_trade(data):
            return
        code = data['code']
        price = data['price']
        volume = data['volume']
        bs_flag = data['bs_flag']
        
        # 计算金额
        amount = price * volume / 10000
        
        # 判断是否为大单
        is_big = amount >= self.amount_threshold or volume >= self.volume_threshold
        # 见过有效成交但没有大单，才能把大单次数记为零。
        stats = self.daily_stats[code]
        self.last_updates[code] = data.get('timestamp', datetime.datetime.now())
        
        if is_big:
            order_info = {
                'code': code,
                'time': data.get('time'),
                'price': price,
                'volume': volume,
                'amount': amount,
                'side': '买' if bs_flag == 'B' else '卖' if bs_flag == 'S' else '撤',
                'timestamp': self.last_updates[code]
            }
            
            self.big_orders.append(order_info)
            
            # 更新统计
            if bs_flag == 'B':
                stats['big_buy_count'] += 1
                stats['big_buy_amount'] += amount
            elif bs_flag == 'S':
                stats['big_sell_count'] += 1
                stats['big_sell_amount'] += amount
            
            # 触发预警
            if self.alert_callback:
                self.alert_callback(order_info)
            
            logger.info(f"[大单] {code} {order_info['side']} {amount:.2f}万 {volume}股 @ {price:.2f}")
    
    def on_order(self, data: Dict):
        """处理逐笔委托数据（监控大单挂单）"""
        code = data['code']
        price = data['price']
        volume = data['volume']
        side = data['side']
        order_type = data['order_type']
        
        # 只监控正常委托（非撤单）
        if order_type == 'D':
            return
        
        # 计算金额
        amount = price * volume / 10000
        
        # 判断是否为大单委托
        if amount >= self.amount_threshold or volume >= self.volume_threshold:
            order_info = {
                'code': code,
                'time': data['time'],
                'price': price,
                'volume': volume,
                'amount': amount,
                'side': '买' if side == 'B' else '卖',
                'type': '委托',
                'timestamp': data['timestamp']
            }
            
            logger.info(f"[大单委托] {code} {order_info['side']} {amount:.2f}万 {volume}股 @ {price:.2f}")
    
    def get_stats(self, code: Optional[str] = None) -> Dict:
        """获取统计信息"""
        if code:
            return dict(self.daily_stats.get(code, {}))
        return dict(self.daily_stats)
    
    def get_recent_big_orders(self, code: Optional[str] = None, limit: int = 20) -> List[Dict]:
        """获取最近的大单"""
        if code:
            orders = [o for o in self.big_orders if o['code'] == code]
        else:
            orders = self.big_orders
        return orders[-limit:]


class FundFlowMonitor:
    """资金流向监控器"""
    
    def __init__(self, window_seconds: int = 60):
        """
        初始化资金流向监控
        
        Args:
            window_seconds: 统计窗口（秒）
        """
        self.window_seconds = window_seconds
        self.flows: Dict[str, FundFlow] = {}
        self.history: List[Dict] = []  # 历史记录
    
    def on_trans(self, data: Dict):
        """处理逐笔成交数据，更新资金流向"""
        if not _valid_trade(data):
            return
        code = data['code']
        price = data['price']
        volume = data['volume']
        bs_flag = data['bs_flag']
        
        # 获取或创建资金流向对象
        if code not in self.flows:
            self.flows[code] = FundFlow(code=code)
        
        flow = self.flows[code]
        amount = price * volume / 10000
        
        # 更新流向
        if bs_flag == 'B':  # 主动买入
            flow.buy_amount += amount
            flow.buy_volume += volume
            if amount >= 100:  # 大单
                flow.big_buy_amount += amount
                
        elif bs_flag == 'S':  # 主动卖出
            flow.sell_amount += amount
            flow.sell_volume += volume
            if amount >= 100:  # 大单
                flow.big_sell_amount += amount
        
        flow.last_update = data.get('timestamp', datetime.datetime.now())
    
    def get_flow(self, code: str) -> Optional[FundFlow]:
        """获取单只股票的资金流向"""
        return self.flows.get(code)
    
    def get_all_flows(self) -> Dict[str, FundFlow]:
        """获取所有股票的资金流向"""
        return dict(self.flows)
    
    def get_top_inflow(self, limit: int = 5) -> List[FundFlow]:
        """获取净流入最多的股票"""
        sorted_flows = sorted(self.flows.values(), 
                             key=lambda x: x.net_amount, 
                             reverse=True)
        return sorted_flows[:limit]
    
    def get_top_outflow(self, limit: int = 5) -> List[FundFlow]:
        """获取净流出最多的股票"""
        sorted_flows = sorted(self.flows.values(), 
                             key=lambda x: x.net_amount)
        return sorted_flows[:limit]
    
    def reset(self):
        """重置统计"""
        self.flows.clear()
        self.history.clear()
        logger.info("Fund flow statistics reset")
    
    def __str__(self):
        """打印资金流向汇总"""
        lines = ["\n=== 资金流向汇总 ==="]
        for code, flow in sorted(self.flows.items(), 
                                key=lambda x: abs(x[1].net_amount), 
                                reverse=True):
            lines.append(str(flow))
        return "\n".join(lines)
