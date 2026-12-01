#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻采集动态频率调整模块

根据重要新闻占比自动调整采集频率：
- 重要新闻占比高 → 缩短采集间隔
- 重要新闻占比低 → 恢复默认间隔
"""

import sys
import os
import json
from datetime import datetime, timedelta
from typing import Dict, Tuple

sys.path.insert(0, r'.')

from core.database import _get_conn

# 默认配置
DEFAULT_INTERVAL_MINUTES = 30  # 默认30分钟
MIN_INTERVAL_MINUTES = 5       # 最小5分钟
MAX_INTERVAL_MINUTES = 60      # 最大60分钟

# 调整阈值
HIGH_IMPORTANT_RATIO = 0.3     # 重要新闻占比>30%视为高
LOW_IMPORTANT_RATIO = 0.1      # 重要新闻占比<10%视为低


def get_news_stats(hours: int = 2) -> Dict:
    """获取最近N小时的新闻统计"""
    conn = _get_conn()
    cursor = conn.cursor()
    
    since = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    
    cursor.execute('''
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN is_important = 1 THEN 1 ELSE 0 END) as important_count
        FROM news_records
        WHERE crawl_time >= ?
    ''', (since,))
    
    row = cursor.fetchone()
    conn.close()
    
    total = row[0] or 0
    important = row[1] or 0
    ratio = important / total if total > 0 else 0
    
    return {
        'total': total,
        'important': important,
        'ratio': ratio,
        'since': since
    }


def calculate_next_interval(stats: Dict) -> int:
    """根据统计计算下次采集间隔（分钟）"""
    ratio = stats['ratio']
    total = stats['total']
    
    # 数据量太少时不调整
    if total < 10:
        return DEFAULT_INTERVAL_MINUTES
    
    # 根据重要新闻占比调整
    if ratio >= HIGH_IMPORTANT_RATIO:
        # 重要新闻多，缩短间隔
        new_interval = max(MIN_INTERVAL_MINUTES, DEFAULT_INTERVAL_MINUTES // 2)
        reason = f"重要新闻占比{ratio:.1%}≥{HIGH_IMPORTANT_RATIO:.0%}，缩短间隔"
    elif ratio <= LOW_IMPORTANT_RATIO:
        # 重要新闻少，恢复默认
        new_interval = DEFAULT_INTERVAL_MINUTES
        reason = f"重要新闻占比{ratio:.1%}≤{LOW_IMPORTANT_RATIO:.0%}，恢复默认"
    else:
        # 中间状态，保持当前
        new_interval = DEFAULT_INTERVAL_MINUTES
        reason = f"重要新闻占比{ratio:.1%}，保持默认"
    
    return new_interval, reason


def get_current_interval() -> int:
    """从数据库获取当前采集间隔"""
    try:
        from core.business_config import get_raw
        return int(get_raw(
            "news_fetch_interval_minutes", DEFAULT_INTERVAL_MINUTES
        ))
    except Exception:
        return DEFAULT_INTERVAL_MINUTES


def save_interval(minutes: int, reason: str = ''):
    """保存采集间隔到数据库"""
    from core.business_config import set as set_business_config
    set_business_config("news_fetch_interval_minutes", minutes, reason)


def adjust_fetch_interval() -> Tuple[int, str]:
    """
    调整采集频率的主函数
    
    Returns:
        (new_interval_minutes, reason)
    """
    # 1. 获取最近新闻统计
    stats = get_news_stats(hours=2)
    
    # 2. 计算新间隔
    new_interval, reason = calculate_next_interval(stats)
    
    # 3. 获取当前间隔
    current_interval = get_current_interval()
    
    # 4. 如果变化了，保存新配置
    if new_interval != current_interval:
        save_interval(new_interval, reason)
        action = f"{current_interval}分钟 → {new_interval}分钟"
    else:
        action = f"保持{current_interval}分钟"
    
    return new_interval, f"{action} | {reason} | 统计: {stats['important']}/{stats['total']}={stats['ratio']:.1%}"


def get_interval_report() -> str:
    """获取频率调整报告"""
    stats = get_news_stats(hours=2)
    current = get_current_interval()
    
    report = f"""[新闻采集频率报告]
━━━━━━━━━━━━━━━━━━━━━
当前间隔: {current}分钟
默认间隔: {DEFAULT_INTERVAL_MINUTES}分钟
范围: {MIN_INTERVAL_MINUTES}-{MAX_INTERVAL_MINUTES}分钟

最近2小时统计:
  总新闻: {stats['total']}条
  重要新闻: {stats['important']}条
  重要占比: {stats['ratio']:.1%}

调整阈值:
  高: >={HIGH_IMPORTANT_RATIO:.0%} -> 缩短间隔
  低: <={LOW_IMPORTANT_RATIO:.0%} -> 恢复默认
━━━━━━━━━━━━━━━━━━━━━"""
    
    return report


if __name__ == '__main__':
    # 测试
    print(get_interval_report())
    print()
    
    new_interval, info = adjust_fetch_interval()
    print(f'调整结果: {new_interval}分钟')
    print(f'详情: {info}')
