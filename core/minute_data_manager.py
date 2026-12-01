#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
分钟数据管理工具
- 按年份分表存储
- 自动归档旧数据
"""

import os
import sys
sys.path.insert(0, r'.')

from core.database import get_conn

def create_year_table(year):
    """创建指定年份的分钟数据表"""
    table_name = f'minute_data_{year}'
    with get_conn() as conn:
        conn.execute(f'''
            CREATE TABLE IF NOT EXISTS {table_name} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_code TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                trade_time TEXT NOT NULL,
                open REAL,
                high REAL,
                low REAL,
                close REAL,
                volume INTEGER,
                amount REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ts_code, trade_date, trade_time)
            )
        ''')
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{table_name}_ts_date ON {table_name}(ts_code, trade_date)')
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{table_name}_time ON {table_name}(trade_date, trade_time)')
        print(f'[OK] Table {table_name} created')

def get_table_for_date(trade_date):
    """根据日期获取对应的表名"""
    year = trade_date[:4]  # 2026-04-01 -> 2026
    return f'minute_data_{year}'

def insert_minute_data(ts_code, trade_date, trade_time, open_p, high, low, close, volume, amount):
    """插入分钟数据到对应年份的表"""
    table_name = get_table_for_date(trade_date)
    with get_conn() as conn:
        conn.execute(f'''
            INSERT OR REPLACE INTO {table_name} 
            (ts_code, trade_date, trade_time, open, high, low, close, volume, amount)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (ts_code, trade_date, trade_time, open_p, high, low, close, volume, amount))

def query_minute_data(ts_code, start_date, end_date):
    """查询分钟数据（自动跨表查询）"""
    start_year = int(start_date[:4])
    end_year = int(end_date[:4])
    
    results = []
    with get_conn() as conn:
        for year in range(start_year, end_year + 1):
            table_name = f'minute_data_{year}'
            # 检查表是否存在
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (table_name,)
            )
            if cursor.fetchone():
                cursor = conn.execute(f'''
                    SELECT * FROM {table_name}
                    WHERE ts_code = ? AND trade_date BETWEEN ? AND ?
                    ORDER BY trade_date, trade_time
                ''', (ts_code, start_date, end_date))
                results.extend(cursor.fetchall())
    
    return results

def get_stats():
    """获取分钟数据统计"""
    with get_conn() as conn:
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'minute_data_%'"
        )
        tables = [r[0] for r in cursor.fetchall()]
        
        print('Minute data tables:')
        total_records = 0
        for table in sorted(tables):
            cursor = conn.execute(f'SELECT COUNT(*) FROM {table}')
            count = cursor.fetchone()[0]
            total_records += count
            print(f'  {table}: {count:,} records')
        
        print(f'\nTotal: {total_records:,} records')

if __name__ == '__main__':
    # 创建2026年表
    create_year_table(2026)
    get_stats()
