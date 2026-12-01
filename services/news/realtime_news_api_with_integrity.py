#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻采集增强版 - 带完整性记录和检查

在原有 RealtimeNewsAPI 基础上增加：
1. 每次采集记录时间范围和条数
2. 采集后自动检查完整性
3. 发现问题立即告警
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta
from services.news.realtime_news_api import RealtimeNewsAPI, NewsItem
from core.news_integrity_checker import get_integrity_checker
import logging

logger = logging.getLogger(__name__)


class RealtimeNewsAPIWithIntegrity(RealtimeNewsAPI):
    """
    带完整性记录的 RealtimeNewsAPI
    """
    
    def __init__(self, api_key: str = None):
        super().__init__(api_key)
        self.integrity_checker = get_integrity_checker()
    
    def fetch_incremental(self, limit: int = 500, adaptive: bool = True) -> list:
        """
        增量获取新闻 - 带完整性记录和检查
        """
        fetch_start = datetime.now()
        window_hours = self._get_current_window_hours() if adaptive else 1.0
        
        try:
            # 调用父类方法获取新闻
            news_items = super().fetch_incremental(limit=limit, adaptive=adaptive)
            
            fetch_end = datetime.now()
            actual_start = fetch_start - timedelta(hours=window_hours)
            
            # 记录成功采集
            self.integrity_checker.record_fetch(
                start_time=actual_start,
                end_time=fetch_end,
                item_count=len(news_items),
                api_status='success',
                window_hours=window_hours
            )
            
            logger.info(f"采集完成: {len(news_items)}条, 窗口={window_hours}h")
            
            # 检查完整性（检查最近2小时，确保覆盖本次采集）
            self._check_after_fetch()
            
            return news_items
            
        except Exception as e:
            # 记录失败
            fetch_end = datetime.now()
            self.integrity_checker.record_fetch(
                start_time=fetch_start - timedelta(hours=window_hours),
                end_time=fetch_end,
                item_count=0,
                api_status='failed',
                window_hours=window_hours,
                error_msg=str(e)[:200]
            )
            logger.error(f"采集失败: {e}")
            raise
    
    def _check_after_fetch(self):
        """采集后检查完整性，发现问题立即告警"""
        try:
            result = self.integrity_checker.check_integrity(hours=2)
            
            # 只有error级别才推送告警
            if result['status'] == 'error':
                from core.feishu_bot import send_text_message
                
                message = (
                    f"🚨 新闻采集异常告警\n"
                    f"━━━━━━━━━━━━━━━━━━━━━\n"
                    f"时间: {datetime.now().strftime('%H:%M')}\n"
                    f"覆盖率: {result['coverage_ratio']*100:.1f}%\n"
                    f"\n问题:\n"
                )
                for alert in result['alerts'][:5]:  # 最多显示5条
                    message += f"  • {alert}\n"
                
                message += "━━━━━━━━━━━━━━━━━━━━━"
                
                send_text_message(message)
                logger.warning(f"新闻完整性异常: {result['alerts']}")
            
        except Exception as e:
            logger.error(f"完整性检查失败: {e}")


# 兼容性：保持原有导入方式
def get_news_api(api_key: str = None):
    """获取带完整性记录的API实例"""
    return RealtimeNewsAPIWithIntegrity(api_key)
