#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻数据完整性校验模块

功能：
1. 记录每次采集的时间范围和条数
2. 检查时间区间是否连续（无遗漏）
3. 发现异常时告警
"""

import os
import sys
import logging
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.database import get_conn

logger = logging.getLogger(__name__)


@dataclass
class FetchRecord:
    """采集记录"""
    id: int
    fetch_time: datetime
    start_time: datetime
    end_time: datetime
    item_count: int
    api_status: str
    window_hours: float
    

class NewsIntegrityChecker:
    """新闻数据完整性检查器"""
    
    def __init__(self):
        self._init_table()
    
    def _init_table(self):
        """初始化采集记录表"""
        with get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS news_fetch_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fetch_time TEXT DEFAULT (datetime('now','localtime')),
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    item_count INTEGER DEFAULT 0,
                    api_status TEXT DEFAULT 'success',
                    window_hours REAL DEFAULT 1.0,
                    error_msg TEXT,
                    is_recovered INTEGER DEFAULT 0,
                    recovered_at TEXT,
                    created_at TEXT DEFAULT (datetime('now','localtime'))
                )
            """)
            
            # 创建索引
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_fetch_log_time 
                ON news_fetch_log(fetch_time)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_fetch_log_range 
                ON news_fetch_log(start_time, end_time)
            """)
    
    def record_fetch(self, start_time: datetime, end_time: datetime, 
                     item_count: int, api_status: str = 'success',
                     window_hours: float = 1.0, error_msg: str = None):
        """记录一次采集"""
        try:
            with get_conn() as conn:
                conn.execute("""
                    INSERT INTO news_fetch_log 
                    (start_time, end_time, item_count, api_status, window_hours, error_msg)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    start_time.strftime('%Y-%m-%d %H:%M:%S'),
                    end_time.strftime('%Y-%m-%d %H:%M:%S'),
                    item_count,
                    api_status,
                    window_hours,
                    error_msg
                ))
            logger.info(f"记录采集: {start_time}~{end_time}, {item_count}条")
        except Exception as e:
            logger.error(f"记录采集失败: {e}")
    
    def check_integrity(self, hours: int = 24) -> Dict:
        """
        检查最近N小时的数据完整性
        
        Returns:
            {
                'status': 'ok' | 'warning' | 'error',
                'coverage_ratio': float,  # 覆盖率
                'gaps': List[Tuple[datetime, datetime]],  # 时间空白
                'alerts': List[str],  # 告警信息
                'stats': Dict  # 统计信息
            }
        """
        result = {
            'status': 'ok',
            'coverage_ratio': 0.0,
            'gaps': [],
            'alerts': [],
            'stats': {}
        }
        
        try:
            with get_conn() as conn:
                # 1. 获取最近N小时的采集记录
                cursor = conn.execute("""
                    SELECT start_time, end_time, item_count, api_status
                    FROM news_fetch_log
                    WHERE fetch_time >= datetime('now', '-{} hours')
                    ORDER BY start_time ASC
                """.format(hours))
                
                records = []
                for row in cursor.fetchall():
                    records.append({
                        'start': datetime.fromisoformat(row['start_time'].replace(' ', 'T')),
                        'end': datetime.fromisoformat(row['end_time'].replace(' ', 'T')),
                        'count': row['item_count'],
                        'status': row['api_status']
                    })
                
                if not records:
                    result['status'] = 'error'
                    result['alerts'].append(f'最近{hours}小时无采集记录')
                    return result
                
                # 2. 计算时间覆盖
                now = datetime.now()
                start_boundary = now - timedelta(hours=hours)
                
                # 合并重叠的时间区间
                merged = self._merge_intervals(records)
                
                # 计算总覆盖时长
                total_covered = sum((m['end'] - m['start']).total_seconds() 
                                   for m in merged)
                total_expected = hours * 3600
                result['coverage_ratio'] = min(total_covered / total_expected, 1.0)
                
                # 3. 发现时间空白
                current = start_boundary
                for m in merged:
                    if m['start'] > current + timedelta(minutes=5):  # 5分钟容差
                        result['gaps'].append((current, m['start']))
                    current = max(current, m['end'])
                
                # 4. 生成告警
                if result['coverage_ratio'] < 0.9:
                    result['status'] = 'error'
                    result['alerts'].append(
                        f'覆盖率过低: {result["coverage_ratio"]*100:.1f}%'
                    )
                elif result['coverage_ratio'] < 0.95:
                    result['status'] = 'warning'
                    result['alerts'].append(
                        f'覆盖率不足: {result["coverage_ratio"]*100:.1f}%'
                    )
                
                for gap in result['gaps']:
                    gap_minutes = (gap[1] - gap[0]).total_seconds() / 60
                    result['alerts'].append(
                        f'数据空白: {gap[0].strftime("%H:%M")}~{gap[1].strftime("%H:%M")} ({gap_minutes:.0f}分钟)'
                    )
                
                # 5. 统计信息
                result['stats'] = {
                    'total_records': len(records),
                    'total_items': sum(r['count'] for r in records),
                    'failed_fetches': sum(1 for r in records if r['status'] != 'success'),
                    'coverage_hours': total_covered / 3600
                }
                
        except Exception as e:
            logger.error(f"完整性检查失败: {e}")
            result['status'] = 'error'
            result['alerts'].append(f'检查过程异常: {e}')
        
        return result
    
    def _merge_intervals(self, records: List[Dict]) -> List[Dict]:
        """合并重叠的时间区间"""
        if not records:
            return []
        
        # 按开始时间排序
        sorted_records = sorted(records, key=lambda x: x['start'])
        
        merged = [{
            'start': sorted_records[0]['start'],
            'end': sorted_records[0]['end']
        }]
        
        for r in sorted_records[1:]:
            last = merged[-1]
            # 如果重叠或相邻（5分钟容差），合并
            if r['start'] <= last['end'] + timedelta(minutes=5):
                last['end'] = max(last['end'], r['end'])
            else:
                merged.append({'start': r['start'], 'end': r['end']})
        
        return merged
    
    def generate_report(self, hours: int = 24) -> str:
        """生成完整性报告"""
        check = self.check_integrity(hours)
        
        lines = [
            f"📊 新闻数据完整性报告（最近{hours}小时）",
            "=" * 50,
            f"状态: {check['status'].upper()}",
            f"时间覆盖率: {check['coverage_ratio']*100:.1f}%",
            "",
            "📈 统计:",
            f"  采集次数: {check['stats'].get('total_records', 0)}",
            f"  新闻总数: {check['stats'].get('total_items', 0)}",
            f"  失败次数: {check['stats'].get('failed_fetches', 0)}",
            f"  覆盖时长: {check['stats'].get('coverage_hours', 0):.1f}小时",
        ]
        
        if check['gaps']:
            lines.extend(["", "⚠️ 时间空白:"])
            for gap in check['gaps']:
                lines.append(f"  {gap[0].strftime('%H:%M')} ~ {gap[1].strftime('%H:%M')}")
        
        if check['alerts']:
            lines.extend(["", "🚨 告警:"])
            for alert in check['alerts']:
                lines.append(f"  • {alert}")
        
        lines.append("=" * 50)
        
        return "\n".join(lines)


# 全局实例
_integrity_checker: Optional[NewsIntegrityChecker] = None

def get_integrity_checker() -> NewsIntegrityChecker:
    """获取完整性检查器实例"""
    global _integrity_checker
    if _integrity_checker is None:
        _integrity_checker = NewsIntegrityChecker()
    return _integrity_checker


if __name__ == '__main__':
    # 测试
    checker = get_integrity_checker()
    
    # 模拟记录一些采集
    now = datetime.now()
    checker.record_fetch(
        start_time=now - timedelta(hours=2),
        end_time=now - timedelta(hours=1),
        item_count=150,
        window_hours=1.0
    )
    
    # 生成报告
    print(checker.generate_report(hours=24))
