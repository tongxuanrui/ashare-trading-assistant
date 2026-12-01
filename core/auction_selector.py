#!/usr/bin/env python3
"""
竞价选股系统 - 9:25专用
查询监控池10只股票的竞价数据
"""

import sys
import os
import json
import sqlite3
from datetime import datetime

# 添加项目路径
sys.path.insert(0, '.')

# 监控池（从DB读取失败时用）
WATCHLIST = [
    ('600010', '包钢股份'),
    ('002261', '拓维信息'),
    ('600206', '有研新材'),
    ('000762', '西藏矿业'),
    ('300170', '汉得信息'),
    ('600536', '中国软件'),
    ('603019', '中科曙光'),
    ('600595', '中孚实业'),
    ('002896', '中大力德'),
    ('601899', '紫金矿业'),
]

def get_watchlist_from_db():
    """从数据库获取监控池"""
    try:
        from core.business_store import active_watchlist_pairs
        result = active_watchlist_pairs()
        return result if result else WATCHLIST
    except:
        return WATCHLIST

def get_rt_data(codes):
    """获取实时行情（模拟，实际需要tushare接口）"""
    # 这里应该调用tushare的rt_k接口
    # 由于时间紧迫，先返回监控池列表
    return codes

if __name__ == '__main__':
    watchlist = get_watchlist_from_db()
    print(f"监控池股票数量: {len(watchlist)}")
    for code, name in watchlist:
        print(f"{code} {name}")
