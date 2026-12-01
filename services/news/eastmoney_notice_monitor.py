#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
东方财富公告监控模块

监控持仓股的最新公告
"""

import os
import sys
import json
import logging
from datetime import datetime, timedelta
from typing import List, Dict, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.database import get_current_holdings, save_news_batch
from core.feishu_bot import send_text_message

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 东方财富公告 API
NOTICE_API_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"


def fetch_stock_notices(stock_code: str, market: str = "A", limit: int = 5) -> List[Dict]:
    """
    获取单只股票的最新公告
    
    Args:
        stock_code: 股票代码（如 600010）
        market: 市场类型（A=沪深）
        limit: 返回条数
        
    Returns:
        公告列表
    """
    try:
        import requests
        
        params = {
            'sr': '-1',  # 按时间倒序
            'page_size': limit,
            'page_index': 1,
            'ann_type': market,
            'stock_code': stock_code
        }
        
        resp = requests.get(NOTICE_API_URL, params=params, timeout=10)
        
        if resp.status_code != 200:
            logger.warning(f"获取 {stock_code} 公告失败: {resp.status_code}")
            return []
        
        data = resp.json()
        notices = data.get('data', {}).get('list', [])
        
        return notices
        
    except Exception as e:
        logger.exception(f"获取 {stock_code} 公告失败: {e}")
        return []


def parse_notice(notice: Dict) -> Optional[Dict]:
    """解析公告数据为统一格式"""
    try:
        title = notice.get('title', '')
        content = notice.get('content', '')
        pub_time = notice.get('notice_date', '')
        code = notice.get('code', '')
        
        # 判断公告重要性
        impact_score = 50
        important_keywords = ['停牌', '复牌', '重组', '收购', '业绩预增', '业绩预减', 
                             '重大合同', '减持', '增持', '股权激励', '分红', '配股']
        
        for kw in important_keywords:
            if kw in title:
                impact_score = 80
                break
        
        return {
            'source': 'eastmoney:公告',
            'source_id': notice.get('art_code', ''),
            'title': title,
            'content': content[:500] if content else '',  # 截取前500字
            'url': notice.get('url', ''),
            'publish_time': pub_time,
            'impact_score': impact_score,
            'sentiment': 'neutral',
            'category': 'announcement',
            'related_stocks': code,
            'related_sectors': '',
            'keywords': ''
        }
        
    except Exception as e:
        logger.warning(f"解析公告失败: {e}")
        return None


def check_holdings_notices() -> Dict:
    """
    检查所有持仓股的最新公告
    
    Returns:
        {'checked': int, 'new_notices': int, 'important': int}
    """
    holdings = get_current_holdings()
    
    if not holdings:
        return {'checked': 0, 'new_notices': 0, 'important': 0}
    
    all_notices = []
    important_notices = []
    
    for holding in holdings:
        code = holding['code']
        name = holding['name']
        
        # 获取最新公告
        notices = fetch_stock_notices(code, limit=3)
        
        for notice in notices:
            parsed = parse_notice(notice)
            if parsed:
                # 检查是否是今天的新公告
                pub_date = parsed['publish_time'][:10] if parsed['publish_time'] else ''
                today = datetime.now().strftime('%Y-%m-%d')
                
                if pub_date == today:
                    all_notices.append(parsed)
                    
                    if parsed['impact_score'] >= 80:
                        important_notices.append({
                            **parsed,
                            'stock_name': name
                        })
    
    # 保存到数据库
    if all_notices:
        save_news_batch(all_notices)
    
    # 推送重要公告
    for notice in important_notices[:5]:  # 最多推送5条
        msg = (
            f"📢 持仓股重要公告\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"{notice['stock_name']} ({notice['related_stocks']})\n"
            f"\n{notice['title']}\n"
            f"━━━━━━━━━━━━━━━━━━━━━"
        )
        send_text_message(msg)
    
    return {
        'checked': len(holdings),
        'new_notices': len(all_notices),
        'important': len(important_notices)
    }


def daily_notice_summary():
    """收盘后公告汇总"""
    holdings = get_current_holdings()
    
    if not holdings:
        return
    
    all_today_notices = []
    
    for holding in holdings:
        code = holding['code']
        name = holding['name']
        
        notices = fetch_stock_notices(code, limit=5)
        
        for notice in notices:
            parsed = parse_notice(notice)
            if parsed:
                pub_date = parsed['publish_time'][:10] if parsed['publish_time'] else ''
                today = datetime.now().strftime('%Y-%m-%d')
                
                if pub_date == today:
                    all_today_notices.append({
                        **parsed,
                        'stock_name': name
                    })
    
    if not all_today_notices:
        return
    
    # 格式化汇总消息
    msg_lines = [
        f"📋 今日持仓股公告汇总",
        f"━━━━━━━━━━━━━━━━━━━━━",
        f"共 {len(all_today_notices)} 条公告",
        ""
    ]
    
    for notice in all_today_notices[:10]:  # 最多显示10条
        important_mark = "🔴" if notice['impact_score'] >= 80 else "⚪"
        msg_lines.append(f"{important_mark} {notice['stock_name']}: {notice['title']}")
    
    msg_lines.append("━━━━━━━━━━━━━━━━━━━━━")
    
    send_text_message("\n".join(msg_lines))


if __name__ == "__main__":
    # 测试
    print("测试公告监控...")
    result = check_holdings_notices()
    print(f"检查结果: {result}")
