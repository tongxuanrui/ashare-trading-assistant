#!/usr/bin/env python3
"""
盘前简报AI分析服务
从MQ消费简报，AI分析补充后推送
"""

import sys
import os
sys.stdout = open(sys.stdout.fileno(), mode='w', encoding='utf-8', buffering=1)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests
import logging
from datetime import datetime
from utils.message_queue import get_mq

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('./logs/briefing_ai_service.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('briefing.ai')

FEISHU_WEBHOOK = None  # 未使用；目标飞书由Supervisor统一管理

def analyze_and_enhance(briefing_content):
    """AI分析补充简报"""
    # 基于简报内容，添加AI分析
    enhanced = briefing_content + '\n\n【AI补充分析】\n'
    
    # 简单规则分析（实际应由AI分析）
    if '回调企稳' in briefing_content:
        enhanced += '  - 回调股关注MA20支撑\n'
        enhanced += '  - 等待开盘确认方向\n'
    
    if '+10.00%' in briefing_content or '涨停' in briefing_content:
        enhanced += '  - 昨日涨停股今日可能高开，勿追高\n'
    
    enhanced += '\n【今日策略】\n'
    enhanced += '  1. 关注大盘开盘方向\n'
    enhanced += '  2. 优先处理持仓股做T机会\n'
    enhanced += '  3. 新仓等待明确信号\n'
    
    enhanced += '\n⚠️ 以上分析基于自动生成数据，请结合实时情况决策'
    
    return enhanced

def process_briefing():
    """处理简报"""
    mq = get_mq()
    messages = mq.subscribe('briefing.pending', limit=1)
    
    if not messages:
        logger.info('暂无待处理简报')
        return
    
    msg = messages[0]
    content = msg['data'].get('content', '')
    
    logger.info('获取到简报，开始AI分析补充')
    
    # AI分析补充
    enhanced_content = analyze_and_enhance(content)
    
    # 保存到文件（供我查看）
    with open('./memory/briefing_enhanced.txt', 'w', encoding='utf-8') as f:
        f.write(enhanced_content)
    
    logger.info('简报已分析补充，保存到 briefing_enhanced.txt')
    logger.info('请审核后执行: python push_briefing.py')
    
    # 确认消息已处理
    mq.ack(msg['id'], success=True)

if __name__ == '__main__':
    process_briefing()
