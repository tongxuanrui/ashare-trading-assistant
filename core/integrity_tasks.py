#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻完整性检查任务 - 简化版

只在收盘后生成每日报告，不增加额外定时
"""

from typing import Tuple, Any
from datetime import datetime
import logging

logger = logging.getLogger(__name__)


def task_daily_news_report() -> Tuple[bool, Any]:
    """
    每日新闻采集报告
    
    频率：每天收盘后（15:30）执行一次
    功能：生成并推送当日新闻采集完整性报告
    """
    try:
        from core.news_integrity_checker import get_integrity_checker
        from core.feishu_bot import send_text_message
        
        checker = get_integrity_checker()
        report = checker.generate_report(hours=24)
        
        # 推送到招财进宝群
        send_text_message(report, group='caizhaojinbao')
        
        return True, {'report_sent': True}
        
    except Exception as e:
        logger.error(f"每日报告任务失败: {e}")
        return False, str(e)
