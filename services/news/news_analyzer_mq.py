#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻分析服务（基于消息队列）

流程：
1. 检测新新闻 → 发布到 'news.pending' 频道
2. 童心（AI）订阅 → 分析 → 发布到 'news.analyzed' 频道
3. 本服务订阅 'news.analyzed' → 生成文案 → 推送飞书

特点：
- 完全异步，不阻塞等待
- 基于统一消息队列模块
- 我只做分析，推送自动化
"""

import sys
import os
import time
import logging
import sqlite3
from datetime import datetime

# 设置路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# 配置日志
log_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'logs')
os.makedirs(log_dir, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(os.path.join(log_dir, 'news_analyzer_mq.log'), encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger("news.analyzer.mq")

# 导入消息队列和飞书通知
from utils.message_queue import MessageQueue, get_mq
from utils.feishu_notifier import get_notifier

DB_PATH = './data/openclaw.db'


class NewsAnalyzerMQ:
    """基于消息队列的新闻分析服务"""
    
    def __init__(self):
        self.mq = get_mq()
        self.feishu = get_notifier()
        self.db_path = DB_PATH
        
    def check_and_publish_pending(self):
        """检查新新闻，发布到消息队列"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 获取最近未分析的新闻
            cursor.execute('''
                SELECT id, title, content, source, crawl_time, impact_score
                FROM news_records
                WHERE (analyzed = 0 OR analyzed IS NULL)
                AND crawl_time >= datetime('now', '-1 hour')
                ORDER BY impact_score DESC
                LIMIT 10
            ''')
            
            rows = cursor.fetchall()
            conn.close()
            
            for row in rows:
                news_id, title, content, source, crawl_time, impact_score = row
                
                # 发布到消息队列
                msg_id = self.mq.publish('news.pending', {
                    'news_id': news_id,
                    'title': title,
                    'content': content,
                    'source': source,
                    'crawl_time': crawl_time,
                    'impact_score': impact_score
                })
                
                if msg_id > 0:
                    logger.info(f'发布待分析新闻: {title[:30]}... (msg_id={msg_id})')
                    
                    # 标记为已发布待分析
                    self._mark_published(news_id)
                
        except Exception as e:
            logger.error(f'检查发布新闻失败: {e}')
    
    def _mark_published(self, news_id):
        """标记新闻已发布待分析"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE news_records SET analyzed = 2 WHERE id = ?
            ''', (news_id,))
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f'标记发布状态失败: {e}')
    
    def process_analyzed_news(self, data):
        """处理已分析的新闻"""
        try:
            news_id = data.get('news_id')
            title = data.get('title')
            analysis = data.get('analysis', {})
            
            if not news_id or not analysis:
                logger.warning(f'消息格式不完整: {data}')
                return
            
            logger.info(f'处理已分析新闻: {title[:30]}...')
            
            # 生成推送文案
            push_content = self._generate_push_content(title, analysis)
            
            # 推送到飞书
            impact = analysis.get('impact', '中性')
            title_emoji = '📊'
            if impact == '利好':
                title_emoji = '📈'
            elif impact == '利空':
                title_emoji = '📉'
            
            result = self.feishu.send_alert(push_content, f"{title_emoji} 新闻推送")
            
            if result:
                logger.info(f'推送成功: {title[:30]}...')
                # 更新新闻状态
                self._mark_completed(news_id, analysis)
            else:
                logger.error(f'推送失败: {title[:30]}...')
                # 不抛出异常，避免消费者线程崩溃
        
        except Exception as e:
            logger.error(f'处理已分析新闻异常: {e}')
            import traceback
            logger.error(traceback.format_exc())
    
    def _generate_push_content(self, title, analysis):
        """生成推送文案"""
        impact = analysis.get('impact', '中性')
        sectors = analysis.get('related_sectors', [])
        stocks = analysis.get('related_stocks', [])
        suggestion = analysis.get('suggestion', '关注')
        content = analysis.get('analysis_content', '')
        
        push_text = f"""【{impact}】{title}

【分析】{content}
【建议】{suggestion}"""
        
        if sectors:
            push_text += f"\n【板块】{', '.join(sectors)}"
        if stocks:
            push_text += f"\n【股票】{', '.join(stocks)}"
        
        return push_text
    
    def _mark_completed(self, news_id, analysis):
        """标记新闻分析完成"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE news_records 
                SET analyzed = 1,
                    impact_type = ?,
                    related_sectors = ?,
                    related_stocks = ?,
                    suggestion = ?,
                    analysis_content = ?
                WHERE id = ?
            ''', (
                analysis.get('impact'),
                ','.join(analysis.get('related_sectors', [])),
                ','.join(analysis.get('related_stocks', [])),
                analysis.get('suggestion'),
                analysis.get('analysis_content'),
                news_id
            ))
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f'标记完成状态失败: {e}')
    
    def run(self):
        """运行服务"""
        logger.info('=' * 60)
        logger.info('新闻分析服务启动（基于消息队列）')
        logger.info('=' * 60)
        
        # 启动消费者：订阅已分析的新闻
        self.mq.start_polling('news.analyzed', self.process_analyzed_news, interval=5)
        logger.info('已订阅 news.analyzed 频道')
        
        # 主循环：定时检查新新闻
        loop_count = 0
        while True:
            try:
                loop_count += 1
                logger.info(f'主循环第 {loop_count} 次执行')
                self.check_and_publish_pending()
                logger.info('检查完成，等待30秒...')
                time.sleep(30)  # 每30秒检查一次新新闻
            except Exception as e:
                logger.error(f'主循环错误: {e}')
                import traceback
                logger.error(traceback.format_exc())
                time.sleep(30)


def main():
    import signal
    
    service = NewsAnalyzerMQ()
    
    def signal_handler(signum, frame):
        logger.info('收到停止信号')
        service.mq.stop_polling()
        sys.exit(0)
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        service.run()
    except KeyboardInterrupt:
        logger.info('用户中断')
        service.mq.stop_polling()


if __name__ == '__main__':
    main()
