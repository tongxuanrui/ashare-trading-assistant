#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻分析自动化服务

功能：
1. 读取未分析的新闻
2. 调用AI（童心）进行核心分析（真假判断、影响分析、关联股票）
3. 根据分析结果自动生成推送文案
4. 自动推送到飞书
5. 标记新闻为已处理

特点：
- 只让AI做核心价值分析（判断、影响、关联）
- 文案生成和推送自动化，零Token消耗
- 支持分级处理（重要/普通新闻）
"""

import sys
import os
import time
import logging
import sqlite3
from datetime import datetime, timedelta

# 设置路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# 配置日志
log_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'logs')
os.makedirs(log_dir, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(os.path.join(log_dir, 'news_analyzer.log'), encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger("news.analyzer.service")

# 导入统一飞书通知模块
from utils.feishu_notifier import get_notifier

# 数据库路径
DB_PATH = './data/openclaw.db'

# 初始化飞书通知器
feishu_notifier = get_notifier()


class NewsAnalyzerService:
    """新闻分析服务"""
    
    def __init__(self):
        self.db_path = DB_PATH
        self.check_interval = 60  # 每60秒检查一次新新闻
        
    def get_unanalyzed_news(self, limit=10):
        """获取未分析的新闻"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 获取最近1小时内未分析的新闻
            one_hour_ago = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
            
            cursor.execute("""
                SELECT id, title, content, source, crawl_time, impact_score 
                FROM news_records 
                WHERE analyzed = 0 OR analyzed IS NULL
                AND crawl_time >= ?
                ORDER BY impact_score DESC, crawl_time DESC
                LIMIT ?
            """, (one_hour_ago, limit))
            
            rows = cursor.fetchall()
            conn.close()
            
            news_list = []
            for row in rows:
                news_list.append({
                    'id': row[0],
                    'title': row[1],
                    'content': row[2],
                    'source': row[3],
                    'crawl_time': row[4],
                    'impact_score': row[5] or 0
                })
            
            return news_list
            
        except Exception as e:
            logger.error(f"获取未分析新闻失败: {e}")
            return []
    
    def wait_for_analysis(self, news, timeout=300):
        """
        等待童心（AI）分析结果
        通过数据库或消息队列获取分析结论
        
        返回：分析结果字典，或None（超时）
        """
        news_id = news['id']
        start_time = time.time()
        
        logger.info(f"等待AI分析新闻: {news['title'][:30]}...")
        
        # 将新闻标记为待分析，推送到分析队列
        self.mark_news_pending_analysis(news_id)
        
        # 轮询等待分析结果（最多5分钟）
        while time.time() - start_time < timeout:
            analysis = self.get_analysis_result(news_id)
            if analysis:
                logger.info(f"获取到AI分析结果: {news['title'][:30]}...")
                return analysis
            time.sleep(5)  # 每5秒检查一次
        
        logger.warning(f"等待AI分析超时: {news['title'][:30]}...")
        return None
    
    def mark_news_pending_analysis(self, news_id):
        """标记新闻为待分析状态"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE news_records 
                SET analyzed = 2,  -- 2表示待分析
                    pending_at = ?
                WHERE id = ?
            """, (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), news_id))
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"标记待分析失败: {e}")
    
    def get_analysis_result(self, news_id):
        """从数据库获取AI分析结果"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("""
                SELECT impact_type, related_sectors, related_stocks, suggestion, analysis_content
                FROM news_records 
                WHERE id = ? AND analyzed = 1
            """, (news_id,))
            row = cursor.fetchone()
            conn.close()
            
            if row:
                return {
                    'impact': row[0] or '中性',
                    'related_sectors': row[1].split(',') if row[1] else [],
                    'related_stocks': row[2].split(',') if row[2] else [],
                    'suggestion': row[3] or '关注',
                    'analysis_content': row[4] or ''
                }
            return None
        except Exception as e:
            logger.error(f"获取分析结果失败: {e}")
            return None
    
    def generate_push_content(self, news, analysis):
        """
        自动生成推送文案
        基于新闻内容和简单分析结果
        """
        title = news['title']
        source = news['source']
        impact = analysis['impact']
        sectors = analysis['related_sectors']
        
        # 根据影响类型选择表情
        emoji = '📊'
        if impact == '利好':
            emoji = '📈'
        elif impact == '利空':
            emoji = '📉'
        
        # 生成文案
        content = f"""{emoji} 【{impact}】{title}

【来源】{source}
【时间】{news['crawl_time'][:16]}
【影响】{impact}"""
        
        if sectors:
            content += f"\n【关联板块】{', '.join(sectors)}"
        
        if analysis['is_urgent']:
            content += "\n\n⚠️ 重要新闻，建议关注"
        
        return content
    
    def mark_news_analyzed(self, news_id, analysis_result):
        """标记新闻为已分析"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute("""
                UPDATE news_records 
                SET analyzed = 1, 
                    analyzed_at = ?,
                    impact_type = ?,
                    related_sectors = ?
                WHERE id = ?
            """, (
                datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                analysis_result['impact'],
                ','.join(analysis_result['related_sectors']),
                news_id
            ))
            
            conn.commit()
            conn.close()
            
        except Exception as e:
            logger.error(f"标记新闻已分析失败: {e}")
    
    def process_news(self, news):
        """处理单条新闻"""
        logger.info(f"处理新闻: {news['title'][:30]}...")
        
        # 1. 等待AI（童心）分析结果
        analysis = self.wait_for_analysis(news, timeout=300)
        
        if not analysis:
            logger.warning(f"未获取到AI分析结果，跳过: {news['title'][:30]}...")
            return
        
        # 2. 生成推送文案（自动化）
        push_content = self.generate_push_content(news, analysis)
        
        # 3. 推送到飞书
        title = "📰 新闻推送"
        if analysis.get('impact') in ['利好', '利空'] and analysis.get('related_stocks'):
            title = "🚨 重要新闻"
        
        result = feishu_notifier.send_alert(push_content, title)
        
        if result:
            logger.info(f"新闻推送成功: {news['title'][:30]}...")
        else:
            logger.error(f"新闻推送失败: {news['title'][:30]}...")
    
    def run(self):
        """运行服务主循环"""
        logger.info("=" * 60)
        logger.info("新闻分析自动化服务启动")
        logger.info(f"检查间隔: {self.check_interval}秒")
        logger.info("=" * 60)
        
        while True:
            try:
                # 获取未分析新闻
                news_list = self.get_unanalyzed_news(limit=5)
                
                if news_list:
                    logger.info(f"发现 {len(news_list)} 条未分析新闻")
                    
                    for news in news_list:
                        self.process_news(news)
                        time.sleep(2)  # 避免发送过快
                else:
                    logger.debug("暂无新新闻")
                
                # 等待下次检查
                time.sleep(self.check_interval)
                
            except Exception as e:
                logger.error(f"服务运行错误: {e}")
                time.sleep(self.check_interval)


def main():
    """主函数"""
    import signal
    
    service = NewsAnalyzerService()
    
    def signal_handler(signum, frame):
        logger.info(f"收到信号 {signum}，停止服务...")
        sys.exit(0)
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        service.run()
    except KeyboardInterrupt:
        logger.info("用户中断，服务停止")


if __name__ == "__main__":
    main()
