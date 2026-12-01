# -*- coding: utf-8 -*-
"""
Level-2 预警管理
"""
import logging
import datetime
from typing import Dict, List, Callable, Optional
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass
class Alert:
    """预警信息"""
    alert_type: str  # 预警类型: big_order, fund_flow, price_change
    code: str
    message: str
    data: Dict
    timestamp: datetime.datetime
    
    def to_dict(self) -> Dict:
        return {
            'alert_type': self.alert_type,
            'code': self.code,
            'message': self.message,
            'data': self.data,
            'timestamp': self.timestamp.isoformat()
        }


class AlertManager:
    """预警管理器"""
    
    def __init__(self):
        """初始化预警管理器"""
        self.alerts: List[Alert] = []
        self.handlers: List[Callable] = []
        self.alert_filters: Dict[str, Callable] = {}
        
        # 去重控制
        self.recent_alerts: Dict[str, datetime.datetime] = {}
        self.cooldown_seconds = 60  # 同类型预警冷却时间
    
    def add_handler(self, handler: Callable):
        """添加预警处理器"""
        self.handlers.append(handler)
    
    def remove_handler(self, handler: Callable):
        """移除预警处理器"""
        if handler in self.handlers:
            self.handlers.remove(handler)
    
    def add_filter(self, alert_type: str, filter_fn: Callable):
        """添加预警过滤器"""
        self.alert_filters[alert_type] = filter_fn
    
    def should_alert(self, alert_type: str, code: str) -> bool:
        """检查是否应该发送预警（去重）"""
        key = f"{alert_type}:{code}"
        now = datetime.datetime.now()
        
        if key in self.recent_alerts:
            last_time = self.recent_alerts[key]
            if (now - last_time).seconds < self.cooldown_seconds:
                return False
        
        self.recent_alerts[key] = now
        return True
    
    def send_alert(self, alert_type: str, code: str, message: str, data: Dict):
        """发送预警"""
        # 检查过滤器
        if alert_type in self.alert_filters:
            if not self.alert_filters[alert_type](data):
                return
        
        # 检查去重
        if not self.should_alert(alert_type, code):
            return
        
        # 创建预警
        alert = Alert(
            alert_type=alert_type,
            code=code,
            message=message,
            data=data,
            timestamp=datetime.datetime.now()
        )
        
        self.alerts.append(alert)
        
        # 调用处理器
        for handler in self.handlers:
            try:
                handler(alert)
            except Exception as e:
                logger.error(f"Alert handler error: {e}")
        
        logger.info(f"[ALERT] {alert_type}: {message}")
    
    def big_order_alert(self, code: str, side: str, amount: float, price: float, volume: int):
        """大单预警"""
        message = f"{code} {side}大单 {amount:.2f}万 {volume}股 @ {price:.2f}"
        self.send_alert('big_order', code, message, {
            'side': side,
            'amount': amount,
            'price': price,
            'volume': volume
        })
    
    def fund_flow_alert(self, code: str, net_amount: float, period: str = '1分钟'):
        """资金流向预警"""
        direction = '流入' if net_amount > 0 else '流出'
        message = f"{code} 资金{direction} {abs(net_amount):.2f}万 ({period})"
        self.send_alert('fund_flow', code, message, {
            'net_amount': net_amount,
            'period': period
        })
    
    def abnormal_alert(self, code: str, abnormal_type: str, message: str, data: Dict):
        """异常预警"""
        full_message = f"{code} {abnormal_type}: {message}"
        self.send_alert('abnormal', code, full_message, data)
    
    def get_recent_alerts(self, limit: int = 50) -> List[Alert]:
        """获取最近预警"""
        return self.alerts[-limit:]
    
    def clear(self):
        """清空预警"""
        self.alerts.clear()
        self.recent_alerts.clear()


# 默认预警处理器
def console_alert_handler(alert: Alert):
    """控制台输出预警"""
    print(f"\n🚨 [{alert.alert_type.upper()}] {alert.message}")


def file_alert_handler(filepath: str):
    """文件记录预警"""
    def handler(alert: Alert):
        with open(filepath, 'a', encoding='utf-8') as f:
            f.write(f"{alert.timestamp.isoformat()} | {alert.alert_type} | {alert.message}\n")
    return handler
