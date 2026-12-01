#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
异动监控心跳任务
每15分钟扫描持仓和监控股，发现异动立即调查原因并推送
"""

import sys
sys.path.insert(0, '.')

import logging
from datetime import datetime

from agents.abnormal_move_investigator import get_investigator
from core.database import get_current_holdings, get_watchlist_codes
from core.feishu_bot import send_text_message

logger = logging.getLogger(__name__)


def check_abnormal_moves():
    """
    检查股票异动并推送预警
    
    调用方式:
    - 心跳任务: 每15分钟自动执行
    - 手动触发: python tasks/abnormal_move_alert_task.py
    """
    try:
        # 获取监控列表
        holdings = get_current_holdings()
        watchlist = get_watchlist_codes()
        
        # 合并去重
        all_codes = list(set(list(holdings.keys()) + watchlist))
        
        if not all_codes:
            logger.info("监控列表为空，跳过异动检查")
            return
        
        logger.info(f"开始扫描 {len(all_codes)} 只股票的异动...")
        
        # 扫描异动
        investigator = get_investigator()
        alerts = investigator.scan_and_alert(all_codes)
        
        # 推送预警
        for alert in alerts:
            send_text_message(alert)
            logger.info(f"已推送异动预警")
        
        if not alerts:
            logger.info("未发现显著异动")
        
        return len(alerts)
        
    except Exception as e:
        logger.error(f"异动检查任务失败: {e}")
        raise


def test_investigate_single_stock(ts_code: str):
    """测试单只股票调查"""
    from agents.abnormal_move_investigator import AbnormalMoveInvestigator
    
    investigator = AbnormalMoveInvestigator()
    result = investigator.investigate(ts_code)
    
    if result:
        alert = investigator.generate_alert(result)
        print(alert)
    else:
        print(f"{ts_code} 暂无异动")
    
    investigator.close()


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='异动监控任务')
    parser.add_argument('--test', help='测试单只股票，如 000762.SZ')
    
    args = parser.parse_args()
    
    if args.test:
        test_investigate_single_stock(args.test)
    else:
        count = check_abnormal_moves()
        print(f"扫描完成，发现 {count or 0} 个异动")
