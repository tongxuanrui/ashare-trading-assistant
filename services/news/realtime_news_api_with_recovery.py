#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻采集增强版 - 带失败补偿机制

核心逻辑：
1. 每次采集前检查之前是否有失败的区间
2. 如果有，先补偿获取失败区间的新闻
3. 然后再获取新的增量新闻
4. 补偿成功后更新记录状态
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta
from typing import List, Tuple, Optional
from services.news.realtime_news_api import RealtimeNewsAPI, NewsItem
from core.news_integrity_checker import get_integrity_checker
import logging

logger = logging.getLogger(__name__)


class RealtimeNewsAPIWithRecovery(RealtimeNewsAPI):
    """
    带失败补偿的 RealtimeNewsAPI
    
    自动发现并补偿之前采集失败的区间
    """
    
    def __init__(self, api_key: str = None):
        super().__init__(api_key)
        self.integrity_checker = get_integrity_checker()
    
    def fetch_with_recovery(self, limit: int = 500) -> List[NewsItem]:
        """
        获取新闻 - 带失败补偿
        
        流程：
        1. 查找之前失败的采集记录
        2. 补偿获取失败区间的新闻
        3. 获取新的增量新闻
        4. 返回合并后的结果
        """
        all_news = []
        
        # 步骤1: 补偿之前失败的采集
        failed_intervals = self._get_failed_intervals()
        if failed_intervals:
            logger.info(f"发现{len(failed_intervals)}个失败区间需要补偿")
            for start, end in failed_intervals:
                recovered = self._compensate_fetch(start, end)
                all_news.extend(recovered)
        
        # 步骤2: 获取新的增量新闻（使用自适应窗口）
        try:
            new_news = self.fetch_incremental(limit=limit, adaptive=True)
            all_news.extend(new_news)
        except Exception as e:
            logger.error(f"获取增量新闻失败: {e}")
            # 记录这次失败，下次补偿
            self._record_failed_fetch()
            raise
        
        # 去重（按id/source_id兼容）
        seen = set()
        unique_news = []
        for news in all_news:
            news_id = getattr(news, 'id', None) or getattr(news, 'source_id', None)
            if news_id and news_id not in seen:
                seen.add(news_id)
                unique_news.append(news)
            elif not news_id:
                unique_news.append(news)
        
        logger.info(f"总共获取{len(unique_news)}条新闻（含补偿）")
        return unique_news
    
    def _get_failed_intervals(self, hours: int = 24) -> List[Tuple[datetime, datetime]]:
        """
        获取最近N小时内失败的采集区间
        
        Returns:
            List[(start_time, end_time)] 需要补偿的区间
        """
        try:
            from core.database import get_conn
            
            with get_conn() as conn:
                cursor = conn.execute("""
                    SELECT start_time, end_time
                    FROM news_fetch_log
                    WHERE api_status = 'failed'
                    AND fetch_time >= datetime('now', '-{} hours')
                    AND is_recovered = 0
                    ORDER BY start_time ASC
                """.format(hours))
                
                intervals = []
                for row in cursor.fetchall():
                    start = datetime.fromisoformat(row['start_time'].replace(' ', 'T'))
                    end = datetime.fromisoformat(row['end_time'].replace(' ', 'T'))
                    intervals.append((start, end))
                
                return intervals
                
        except Exception as e:
            logger.error(f"获取失败区间失败: {e}")
            return []
    
    def _compensate_fetch(self, start: datetime, end: datetime) -> List[NewsItem]:
        """
        补偿获取指定区间的新闻
        
        Args:
            start: 开始时间
            end: 结束时间
            
        Returns:
            获取到的新闻列表
        """
        logger.info(f"补偿获取: {start.strftime('%H:%M')}~{end.strftime('%H:%M')}")
        
        try:
            # 计算时间窗口（小时）
            window_hours = (end - start).total_seconds() / 3600
            if window_hours < 0.25:  # 最小15分钟
                window_hours = 0.25
            
            # 调用API获取（不使用自适应，因为区间已经确定）
            news_items = self.fetch_news(
                hours=window_hours,
                limit=500,
                adaptive=False  # 补偿时不用自适应，按实际区间获取
            )
            
            # 过滤时间范围（只保留区间内的）
            filtered = [
                n for n in news_items
                if start <= n.publish_time <= end
            ]
            
            # 标记为已补偿
            self._mark_recovered(start, end)
            
            logger.info(f"补偿成功: {len(filtered)}条")
            return filtered
            
        except Exception as e:
            logger.error(f"补偿失败: {e}")
            return []
    
    def _mark_recovered(self, start: datetime, end: datetime):
        """标记指定区间为已补偿"""
        try:
            from core.database import get_conn
            
            with get_conn() as conn:
                conn.execute("""
                    UPDATE news_fetch_log
                    SET is_recovered = 1, recovered_at = datetime('now','localtime')
                    WHERE start_time = ? AND end_time = ? AND api_status = 'failed'
                """, (
                    start.strftime('%Y-%m-%d %H:%M:%S'),
                    end.strftime('%Y-%m-%d %H:%M:%S')
                ))
                
        except Exception as e:
            logger.error(f"标记补偿状态失败: {e}")
    
    def _record_failed_fetch(self):
        """记录本次采集失败"""
        try:
            now = datetime.now()
            window = self._get_current_window_hours()
            
            self.integrity_checker.record_fetch(
                start_time=now - timedelta(hours=window),
                end_time=now,
                item_count=0,
                api_status='failed',
                window_hours=window,
                error_msg='fetch_incremental failed'
            )
        except Exception as e:
            logger.error(f"记录失败状态失败: {e}")
    
    def _get_current_window_hours(self) -> float:
        """获取当前窗口大小（从父类逻辑复制）"""
        # 这里简化处理，实际应该从父类或配置获取
        return 1.0  # 默认1小时


# 兼容性：保持原有导入方式
def get_news_api_with_recovery(api_key: str = None):
    """获取带补偿机制的API实例"""
    return RealtimeNewsAPIWithRecovery(api_key)
