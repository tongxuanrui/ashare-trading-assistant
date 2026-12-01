"""
统一数据获取模块 - 所有脚本调用这个模块
规则：
1. 价格/行情：Tushare get_realtime_quotes（盘中）/ pro.daily（收盘后）
2. 资金流向：MQTT L2 数据（参考）
3. 盘中绝不用 daily 接口
"""

import sys

import sqlite3
import tushare as ts
import os
from datetime import datetime, time

# 配置
from core.database import DB_PATH
ts.set_token(os.getenv('TUSHARE_TOKEN'))

class DataFetcher:
    """统一数据获取类"""
    
    def __init__(self):
        self.pro = ts.pro_api()
    
    def is_trading_hours(self):
        """判断是否在交易时段（区分午间休市）"""
        now = datetime.now().time()
        # 上午盘 9:30-11:30
        morning = time(9, 30) <= now <= time(11, 30)
        # 下午盘 13:00-15:00
        afternoon = time(13, 0) <= now <= time(15, 0)
        return morning or afternoon
    
    def is_lunch_break(self):
        """判断是否午间休市"""
        now = datetime.now().time()
        return time(11, 30) < now < time(13, 0)
    
    def get_price(self, code):
        """
        获取实时价格 - 统一用 Tushare
        参数: code 如 '601899' 或 '601899.SH'
        """
        # 去掉后缀
        pure_code = code.split('.')[0]
        
        try:
            df = ts.get_realtime_quotes(pure_code)
            if df is not None and not df.empty:
                row = df.iloc[0]
                return {
                    'code': pure_code,
                    'name': row['name'],
                    'price': float(row['price']),
                    'open': float(row['open']),
                    'high': float(row['high']),
                    'low': float(row['low']),
                    'pre_close': float(row['pre_close']),
                    'change': (float(row['price']) - float(row['pre_close'])) / float(row['pre_close']) * 100,
                    'volume': int(row['volume']),
                    'amount': float(row['amount']),
                    'time': row['time']
                }
        except Exception as e:
            print(f'[ERROR] 获取{code}价格失败: {e}')
        return None
    
    def get_money_flow(self, code):
        """
        获取资金流向 - 用 MQTT L2 数据
        返回: 净流入（万元）
        """
        pure_code = code.split('.')[0]
        
        from core.l2_pg import fetchone
        row = fetchone('''
            SELECT 
                SUM(CASE WHEN bs_flag = 'B' THEN trade_amount ELSE 0 END) as buy,
                SUM(CASE WHEN bs_flag = 'S' THEN trade_amount ELSE 0 END) as sell
            FROM l2_trans 
            WHERE code = %s AND trade_date = CURRENT_DATE
        ''', (pure_code,))
        
        if row and row[0]:
            return {
                'buy': row[0] / 10000,
                'sell': row[1] / 10000,
                'net': (row[0] - row[1]) / 10000
            }
        return None
    
    def get_stock_full(self, code, name=None):
        """
        获取股票完整数据（价格+资金流向）
        """
        price_data = self.get_price(code)
        flow_data = self.get_money_flow(code)
        
        if not price_data:
            return None
        
        result = price_data
        if flow_data:
            result['net_flow'] = flow_data['net']
            result['buy_amount'] = flow_data['buy']
            result['sell_amount'] = flow_data['sell']
        
        if name:
            result['name'] = name
            
        return result

# 全局实例
fetcher = DataFetcher()

# 便捷函数
def get_price(code):
    """获取价格"""
    return fetcher.get_price(code)

def get_money_flow(code):
    """获取资金流向"""
    return fetcher.get_money_flow(code)

def get_stock(code, name=None):
    """获取完整数据"""
    return fetcher.get_stock_full(code, name)

if __name__ == '__main__':
    # 测试
    print(f'=== 统一数据模块测试 {datetime.now().strftime("%H:%M:%S")} ===\n')
    
    stocks = [
        ('601899', '紫金矿业'),
        ('002272', '川润股份')
    ]
    
    for code, name in stocks:
        data = get_stock(code, name)
        if data:
            print(f"{data['name']}({code}):")
            print(f"  价格: {data['price']:.2f} ({data['change']:+.2f}%)")
            if 'net_flow' in data:
                print(f"  资金: {data['net_flow']:+.2f}万")
            print()
