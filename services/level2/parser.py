# -*- coding: utf-8 -*-
"""
Level-2 数据解析器
"""
import datetime
from typing import Dict, Optional


class DataParser:
    """数据解析工具类"""
    
    @staticmethod
    def parse_time(time_str: str) -> datetime.time:
        """解析时间字符串 hhmmssmmm -> time对象"""
        if len(time_str) >= 9:
            hour = int(time_str[0:2])
            minute = int(time_str[2:4])
            second = int(time_str[4:6])
            ms = int(time_str[6:9])
            return datetime.time(hour, minute, second, ms * 1000)
        return datetime.time(0, 0, 0)
    
    @staticmethod
    def format_time(time_str: str) -> str:
        """格式化时间 hh:mm:ss.mmm"""
        if len(time_str) >= 9:
            return f"{time_str[0:2]}:{time_str[2:4]}:{time_str[4:6]}.{time_str[6:9]}"
        return time_str
    
    @staticmethod
    def get_side_name(side: str) -> str:
        """获取方向名称"""
        return {'B': '买', 'S': '卖', 'C': '撤'}.get(side, side)
    
    @staticmethod
    def get_order_type_name(order_type: str) -> str:
        """获取订单类型名称"""
        return {'A': '正常', 'D': '撤单', '0': '限价'}.get(order_type, order_type)
    
    @staticmethod
    def calculate_amount(price: float, volume: int) -> float:
        """计算金额（万元）"""
        return price * volume / 10000
