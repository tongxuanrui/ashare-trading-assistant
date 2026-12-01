#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
东方财富公告监控任务

频率：
- 交易时段每30分钟检查一次持仓股公告
- 收盘后15:35汇总当日所有公告
- 重大事项/停牌实时推送
"""

import sys
sys.path.insert(0, '.')

import json
import logging
from datetime import datetime, timedelta
from typing import List, Dict, Optional

from core.database import get_conn, get_current_holdings
from core.feishu_bot import send_text_message
from core.trade_calendar import is_trade_day

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class EastMoneyNoticeMonitor:
    """东方财富公告监控"""
    
    API_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"
    
    def __init__(self):
        self.holdings = []
        self.last_check_time = None
    
    def fetch_notices(self, stock_code: str, hours_back: int = 1) -> List[Dict]:
        """获取单只股票的最新公告"""
        try:
            from tools import web_fetch
            
            # 构造请求URL
            url = f"{self.API_URL}?sr=-1&page_size=20&page_index=1&ann_type=A&stock_code={stock_code}"
            
            result = web_fetch(url=url, extractMode='text')
            if not result or 'text' not in result:
                return []
            
            # 解析JSON
            data = json.loads(result['text'])
            if data.get('success') != 1:
                return []
            
            notices = []
            cutoff_time = datetime.now() - timedelta(hours=hours_back)
            
            for item in data.get('data', {}).get('list', []):
                notice = {
                    'source_id': item.get('art_code', ''),
                    'title': item.get('title', ''),
                    'stock_code': stock_code,
                    'stock_name': item.get('codes', [{}])[0].get('short_name', ''),
                    'publish_time': item.get('display_time', ''),
                    'notice_date': item.get('notice_date', ''),
                    'category': item.get('columns', [{}])[0].get('column_name', '其他'),
                    'url': f"https://data.eastmoney.com/notices/detail/{stock_code}/{item.get('art_code', '')}.html"
                }
                
                # 检查时间
                try:
                    pub_time = datetime.strptime(notice['publish_time'][:19], "%Y-%m-%d %H:%M:%S")
                    if pub_time >= cutoff_time:
                        notices.append(notice)
                except:
                    # 时间解析失败也保留（可能是今日公告）
                    if notice['notice_date'] == datetime.now().strftime('%Y-%m-%d'):
                        notices.append(notice)
            
            return notices
            
        except Exception as e:
            logger.error(f"获取公告失败 {stock_code}: {e}")
            return []
    
    def save_to_db(self, notices: List[Dict]) -> int:
        """保存公告到数据库"""
        if not notices:
            return 0
        
        saved = 0
        with get_conn() as conn:
            for notice in notices:
                try:
                    conn.execute(
                        """INSERT OR IGNORE INTO news_records 
                           (source, source_id, title, url, publish_time, 
                            category, related_stocks, is_pushed, crawl_time)
                           VALUES (?, ?, ?, ?, ?, ?, ?, 0, datetime('now'))
                        """,
                        ('eastmoney_notice', 
                         notice['source_id'],
                         f"[{notice['stock_name']}]{notice['title']}",
                         notice['url'],
                         notice['publish_time'],
                         notice['category'],
                         notice['stock_code'])
                    )
                    saved += 1
                except Exception as e:
                    logger.error(f"保存公告失败: {e}")
        
        return saved
    
    def check_holdings_notices(self) -> List[Dict]:
        """检查持仓股的最新公告"""
        self.holdings = get_current_holdings()
        if not self.holdings:
            logger.info("当前无持仓")
            return []
        
        all_notices = []
        for holding in self.holdings:
            code = holding.get('code', '')
            if not code:
                continue
            
            # 获取最近30分钟的公告
            notices = self.fetch_notices(code, hours_back=1)
            all_notices.extend(notices)
            
        # 保存到数据库
        saved = self.save_to_db(all_notices)
        logger.info(f"持仓股公告检查完成，新增 {saved} 条")
        
        return all_notices
    
    def get_today_all_notices(self) -> List[Dict]:
        """获取当日所有公告（收盘后汇总用）"""
        today = datetime.now().strftime('%Y-%m-%d')
        
        with get_conn() as conn:
            rows = conn.execute(
                """SELECT * FROM news_records 
                   WHERE source = 'eastmoney_notice' 
                   AND date(publish_time) = date(?)
                   ORDER BY publish_time DESC
                """,
                (today,)
            ).fetchall()
            
            return [dict(row) for row in rows]
    
    def format_notice_message(self, notices: List[Dict], title: str = "公告提醒") -> str:
        """格式化公告消息"""
        if not notices:
            return ""
        
        lines = [f"📋 {title}", "━━━━━━━━━━━━━━━━━━━━━"]
        
        for notice in notices[:5]:  # 最多显示5条
            stock = notice.get('related_stocks', '')
            title_text = notice.get('title', '')
            category = notice.get('category', '其他')
            
            # 提取股票名称
            if '[' in title_text and ']' in title_text:
                stock_name = title_text[title_text.find('[')+1:title_text.find(']')]
                title_clean = title_text[title_text.find(']')+1:]
            else:
                stock_name = stock
                title_clean = title_text
            
            lines.append(f"• {stock_name} | {category}")
            lines.append(f"  {title_clean[:40]}...")
        
        if len(notices) > 5:
            lines.append(f"...还有 {len(notices)-5} 条公告")
        
        lines.append("━━━━━━━━━━━━━━━━━━━━━")
        return '\n'.join(lines)
    
    def push_notices(self, notices: List[Dict], force: bool = False):
        """推送公告到飞书"""
        if not notices:
            return
        
        # 检查是否已推送
        with get_conn() as conn:
            for notice in notices:
                source_id = notice.get('source_id', '')
                if not source_id:
                    continue
                
                # 检查是否已推送
                row = conn.execute(
                    "SELECT is_pushed FROM news_records WHERE source_id = ?",
                    (source_id,)
                ).fetchone()
                
                if row and row['is_pushed'] and not force:
                    continue
                
                # 标记为已推送
                conn.execute(
                    "UPDATE news_records SET is_pushed = 1, push_time = datetime('now') WHERE source_id = ?",
                    (source_id,)
                )
        
        # 发送消息到招财进宝群
        message = self.format_notice_message(notices)
        if message:
            send_text_message(message, group='caizhaojinbao')
            logger.info(f"已推送 {len(notices)} 条公告到招财进宝群")


def run_notice_check():
    """运行公告检查（供心跳调用）"""
    monitor = EastMoneyNoticeMonitor()
    
    # 1. 检查持仓股公告
    notices = monitor.check_holdings_notices()
    
    # 2. 推送新公告（重大事项才实时推，普通公告收盘后汇总）
    important_keywords = ['停牌', '复牌', '重组', '并购', '重大合同', '业绩预告', '亏损', '增持', '减持']
    important_notices = []
    
    for notice in notices:
        title = notice.get('title', '').lower()
        if any(kw in title for kw in important_keywords):
            important_notices.append(notice)
    
    if important_notices:
        monitor.push_notices(important_notices)
        logger.info(f"发现 {len(important_notices)} 条重要公告，已推送")
    
    return {
        'checked': True,
        'total_notices': len(notices),
        'important_notices': len(important_notices),
        'holdings_count': len(monitor.holdings)
    }


def run_daily_summary():
    """运行每日公告汇总（收盘后调用）"""
    monitor = EastMoneyNoticeMonitor()
    
    # 获取当日所有公告
    notices = monitor.get_today_all_notices()
    
    if notices:
        monitor.push_notices(notices, force=True)
        logger.info(f"收盘公告汇总：共 {len(notices)} 条")
    else:
        logger.info("今日无公告")
    
    return {
        'summarized': True,
        'total_notices': len(notices)
    }


if __name__ == '__main__':
    # 测试
    result = run_notice_check()
    print(f"检查结果: {result}")
