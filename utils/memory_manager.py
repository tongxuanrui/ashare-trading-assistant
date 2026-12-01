#!/usr/bin/env python3
"""
知识库管理工具
自动归档旧文件，防止知识库膨胀
"""

import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path

WORKSPACE = '.'
MEMORY_DIR = f'{WORKSPACE}/memory'
ARCHIVE_DIR = f'{MEMORY_DIR}/archive'

def archive_daily_memory():
    """每日归档：将昨天的记忆文件移到archive"""
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    src = f'{MEMORY_DIR}/{yesterday}.md'
    dst = f'{ARCHIVE_DIR}/{yesterday}.md'
    
    if os.path.exists(src):
        os.makedirs(ARCHIVE_DIR, exist_ok=True)
        shutil.move(src, dst)
        print(f'归档：{src} -> {dst}')

def weekly_cleanup():
    """每周清理：删除7天前的归档"""
    if not os.path.exists(ARCHIVE_DIR):
        return
    
    cutoff = datetime.now() - timedelta(days=7)
    
    for file in os.listdir(ARCHIVE_DIR):
        if file.endswith('.md'):
            try:
                date_str = file.replace('.md', '')
                file_date = datetime.strptime(date_str, '%Y-%m-%d')
                if file_date < cutoff:
                    os.remove(f'{ARCHIVE_DIR}/{file}')
                    print(f'删除旧文件：{file}')
            except:
                pass

def monthly_cleanup():
    """每月清理：删除30天前的所有归档"""
    if not os.path.exists(ARCHIVE_DIR):
        return
    
    cutoff = datetime.now() - timedelta(days=30)
    
    for file in os.listdir(ARCHIVE_DIR):
        try:
            date_str = file.replace('.md', '')
            file_date = datetime.strptime(date_str, '%Y-%m-%d')
            if file_date < cutoff:
                os.remove(f'{ARCHIVE_DIR}/{file}')
                print(f'删除旧文件：{file}')
        except:
            pass

if __name__ == '__main__':
    # 每日执行
    archive_daily_memory()
    
    # 周日执行
    if datetime.now().weekday() == 6:  # 周日
        weekly_cleanup()
    
    # 每月1日执行
    if datetime.now().day == 1:
        monthly_cleanup()
