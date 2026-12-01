#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
分钟数据导入器

处理CSV文件导入到数据库
"""

import sys
sys.path.insert(0, '.')

import os
import zipfile
import pandas as pd
from datetime import datetime
from typing import Optional, Tuple
from core.database import get_conn


def import_csv_to_db(csv_path: str, year: int, conn) -> Tuple[bool, int]:
    """
    将单个CSV文件导入数据库
    
    Args:
        csv_path: CSV文件路径
        year: 年份
        conn: 数据库连接
        
    Returns:
        (是否成功, 导入记录数)
    """
    try:
        # 读取CSV文件 (UTF-8编码)
        df = pd.read_csv(csv_path, encoding='utf-8')
        
        # 检查必要的列
        required_cols = ['时间', '代码', '名称', '开盘价', '收盘价', '最高价', '最低价', '成交量', '成交额']
        missing_cols = [col for col in required_cols if col not in df.columns]
        if missing_cols:
            return False, 0
        
        # 重命名列以匹配数据库
        df = df.rename(columns={
            '时间': 'trade_time',
            '代码': 'ts_code',
            '名称': 'name',
            '开盘价': 'open',
            '收盘价': 'close',
            '最高价': 'high',
            '最低价': 'low',
            '成交量': 'volume',
            '成交额': 'amount'
        })
        
        # 转换时间格式
        df['trade_time'] = pd.to_datetime(df['trade_time'])
        
        # 转换为字符串格式存储
        df['trade_time'] = df['trade_time'].dt.strftime('%Y-%m-%d %H:%M:%S')
        
        # 导入数据库
        table_name = f'stock_minute_{year}'
        
        # 使用INSERT OR IGNORE避免重复
        for _, row in df.iterrows():
            try:
                conn.execute(f'''
                    INSERT OR IGNORE INTO {table_name} 
                    (ts_code, trade_time, open, high, low, close, volume, amount)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ''', (
                    row['ts_code'],
                    row['trade_time'],
                    float(row['open']),
                    float(row['high']),
                    float(row['low']),
                    float(row['close']),
                    int(row['volume']),
                    float(row['amount'])
                ))
            except Exception as e:
                # 单条记录失败继续
                continue
        
        conn.commit()
        return True, len(df)
        
    except Exception as e:
        print(f"导入失败 {csv_path}: {e}")
        return False, 0


def process_zip_file(zip_path: str, year: int, conn, progress_callback=None) -> Tuple[int, int]:
    """
    处理ZIP文件中的所有CSV
    
    Args:
        zip_path: ZIP文件路径
        year: 年份
        conn: 数据库连接
        progress_callback: 进度回调函数
        
    Returns:
        (成功文件数, 总记录数)
    """
    import tempfile
    import shutil
    
    success_count = 0
    total_records = 0
    
    # 创建临时目录
    temp_dir = tempfile.mkdtemp()
    
    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            csv_files = [f for f in zf.namelist() if f.endswith('.csv')]
            total_files = len(csv_files)
            
            for i, csv_file in enumerate(csv_files):
                # 解压单个文件
                zf.extract(csv_file, temp_dir)
                csv_path = os.path.join(temp_dir, csv_file)
                
                # 导入
                success, records = import_csv_to_db(csv_path, year, conn)
                
                if success:
                    success_count += 1
                    total_records += records
                
                # 删除临时文件
                os.remove(csv_path)
                
                # 进度回调
                if progress_callback:
                    progress_callback(i + 1, total_files, success_count, total_records)
                    
    finally:
        # 清理临时目录
        shutil.rmtree(temp_dir, ignore_errors=True)
    
    return success_count, total_records
