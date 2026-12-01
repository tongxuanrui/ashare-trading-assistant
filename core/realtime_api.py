"""
实时数据获取 - 每次调用都即时查询，不走缓存
"""
import sys

import tushare as ts
import sqlite3
import os
from datetime import datetime

# 配置
DB_PATH = './data/openclaw.db'
TUSHARE_TOKEN = os.getenv('TUSHARE_TOKEN')

def get_price_now(code):
    """
    获取实时价格 - 每次调用都即时查询Tushare
    """
    pure_code = code.split('.')[0]
    
    try:
        ts.set_token(TUSHARE_TOKEN)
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
                'time': row['time'],
                'timestamp': datetime.now().strftime('%H:%M:%S')
            }
    except Exception as e:
        print(f'Error: {e}')
    
    return None

if __name__ == '__main__':
    time_str = datetime.now().strftime('%H:%M:%S')
    print(f'=== 实时数据测试 {time_str} ===\n')
    
    data = get_price_now('002272')
    if data:
        print(f"{data['name']}({data['code']}):")
        print(f"  现价: {data['price']:.2f} ({data['change']:+.2f}%)")
        print(f"  时间: {data['time']} (查询: {data['timestamp']})")
