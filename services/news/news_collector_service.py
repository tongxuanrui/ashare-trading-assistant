#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻采集独立服务

功能：
1. 每天自动启动（8:55首次采集）
2. 每30分钟采集一次新闻
3. 非交易日也运行
4. 崩溃自动重启
5. 独立进程，与主程序分离

启动方式：
    python services/news/news_collector_service.py

或后台运行：
    nohup python services/news/news_collector_service.py > logs/news_collector.log 2>&1 &
"""

import sys
import os
import time
import logging
from datetime import datetime, timedelta

# 设置路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger("news.collector.service")

# 导入新闻采集模块
from services.news.realtime_news_api import fetch_and_save_news

# 导入数据库检查
import sqlite3


# ========== 数据库日志配置 ==========
DB_PATH = './data/openclaw.db'

def log_to_db(service_name: str, level: str, message: str, details: str = None):
    """写入日志到数据库"""
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO service_logs (service_name, level, message, details, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (service_name, level, message, details, datetime.now().isoformat()))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Failed to write log to DB: {e}")

def send_feishu_alert(message: str, title: str = "📰 新闻采集告警"):
    """
    发送飞书告警消息（带3次重试）
    
    Args:
        message: 告警内容
        title: 告警标题
    """
    payload = {
        "msg_type": "post",
        "content": {
            "post": {
                "zh_cn": {
                    "title": title,
                    "content": [
                        [
                            {"tag": "text", "text": message}
                        ]
                    ]
                }
            }
        }
    }
    
    from core.notification_gateway import enqueue_payload
    queued = enqueue_payload(
        payload,
        source="news_collector",
        event_type="news_collector_alert",
        severity="warning",
        dedup_key=f"news_collector:{title}",
    )
    log_to_db("news_collector", "INFO" if queued else "ERROR", f"Alert queued: {title}", message)
    return queued


def check_news_integrity(db_path: str = './data/openclaw.db', hours: int = 48) -> dict:
    """
    检查新闻完整性
    
    Returns:
        {
            'needs_collection': bool,
            'missing_count': int,
            'latest_news_time': str
        }
    """
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
        # 检查最近48小时的新闻数
        check_start = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
        
        cursor.execute("""
            SELECT COUNT(*) FROM news_records 
            WHERE crawl_time >= ?
        """, (check_start,))
        
        count = cursor.fetchone()[0]
        
        # 获取最新新闻时间
        cursor.execute("SELECT MAX(crawl_time) FROM news_records")
        latest = cursor.fetchone()[0]
        
        conn.close()
        
        # 48小时至少应该有100条新闻
        needs_collection = count < 100
        
        return {
            'needs_collection': needs_collection,
            'current_count': count,
            'expected_min': 100,
            'latest_news_time': latest,
            'check_hours': hours
        }
        
    except Exception as e:
        logger.error(f"检查新闻完整性失败: {e}")
        return {'needs_collection': True, 'error': str(e)}


class NewsCollectorService:
    """新闻采集服务"""
    
    def __init__(self):
        self.interval_minutes = 15  # 每15分钟采集一次
        self.first_run_hour = 8     # 首次运行时间（小时）
        self.first_run_minute = 55  # 首次运行时间（分钟）
        self.running = False
        
    def collect_news(self) -> dict:
        """
        执行新闻采集
        
        Returns:
            采集结果
        """
        try:
            logger.info("=" * 50)
            logger.info(f"Starting collection - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            logger.info("=" * 50)
            
            # 调用采集API(增量模式:基于上次采集时间)
            from services.news.realtime_news_api import RealtimeNewsAPI
            api = RealtimeNewsAPI()
            result = api.fetch_incremental(limit=200)
            result_saved = len(result) if isinstance(result, list) else 0
            
            if isinstance(result, list) and result:
                saved = api.save_to_db(result).get('saved', 0)
                skipped = result_saved - saved
                fetched = result_saved
            else:
                saved = 0; skipped = 0; fetched = 0
            
            logger.info(f"Collection done: fetched={fetched}, saved={saved}, skipped={skipped}")
            
            # 记录成功日志到数据库
            log_to_db("news_collector", "INFO", 
                     f"Collection success: {saved} articles", 
                     f"fetched={fetched}, saved={saved}, skipped={skipped}")
            
            return {
                'success': True,
                'saved': saved,
                'skipped': skipped,
                'fetched': fetched,
                'timestamp': datetime.now().isoformat()
            }
            
        except Exception as e:
            logger.error(f"Collection failed: {e}")
            import traceback
            logger.error(traceback.format_exc())
            
            # 记录错误日志到数据库
            log_to_db("news_collector", "ERROR", "Collection failed", str(e))
            
            # 发送飞书告警
            error_msg = f"新闻采集失败！\n时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n错误: {str(e)}"
            send_feishu_alert(error_msg, title="🚨 新闻采集失败告警")
            
            return {
                'success': False,
                'error': str(e),
                'timestamp': datetime.now().isoformat()
            }
    
    def wait_until_first_run(self):
        """等待到首次运行时间（8:55）"""
        now = datetime.now()
        target = now.replace(hour=self.first_run_hour, minute=self.first_run_minute, second=0, microsecond=0)
        
        # 如果今天8:55已过，等到明天8:55
        if now > target:
            target = target + timedelta(days=1)
        
        wait_seconds = (target - now).total_seconds()
        
        logger.info(f"Waiting for first collection: {target.strftime('%Y-%m-%d %H:%M:%S')}")
        logger.info(f"Wait {wait_seconds/60:.1f} minutes...")
        
        time.sleep(wait_seconds)
    
    def run(self):
        """运行服务主循环"""
        logger.info("=" * 50)
        logger.info("News Collector Service Started")
        logger.info(f"Interval: {self.interval_minutes} minutes")
        logger.info(f"First run: {self.first_run_hour:02d}:{self.first_run_minute:02d}")
        logger.info("=" * 50)
        
        self.running = True
        
        # 记录服务启动
        log_to_db("news_collector", "INFO", "Service started", 
                 f"Interval: {self.interval_minutes}min, First run: {self.first_run_hour:02d}:{self.first_run_minute:02d}")
        
        # 启动时检查新闻完整性
        logger.info("Checking news integrity...")
        integrity = check_news_integrity()
        
        if integrity.get('needs_collection'):
            logger.warning(f"News incomplete: {integrity['current_count']} articles in {integrity['check_hours']}h")
            
            # 记录到数据库
            log_to_db("news_collector", "WARNING", "News integrity check failed", 
                     f"{integrity['current_count']} articles in {integrity['check_hours']}h")
            
            # 发送飞书告警
            alert_msg = f"启动时检测到新闻数据不完整！\n近{integrity['check_hours']}小时仅有 {integrity['current_count']} 条新闻\n最新新闻时间: {integrity.get('latest_news_time', '无')}\n正在启动补采..."
            send_feishu_alert(alert_msg, title="⚠️ 新闻数据不完整告警")
            
            logger.info("Starting collection...")
            
            # 连续补采直到满足要求
            for attempt in range(3):
                result = self.collect_news()
                if result['success'] and result['saved'] > 0:
                    logger.info(f"Collection success: {result['saved']} articles")
                    # 重新检查
                    integrity = check_news_integrity()
                    if not integrity['needs_collection']:
                        logger.info("News integrity restored")
                        # 记录恢复日志
                        log_to_db("news_collector", "INFO", "News integrity restored", 
                                 f"{integrity['current_count']} articles")
                        # 发送恢复通知
                        send_feishu_alert(f"新闻数据已恢复正常！\n当前共有 {integrity['current_count']} 条新闻", title="✅ 新闻采集恢复")
                        break
                else:
                    logger.error(f"Collection failed, retry in 5s...")
                    time.sleep(5)
            else:
                # 3次尝试都失败
                log_to_db("news_collector", "CRITICAL", "News integrity recovery failed after 3 attempts")
                send_feishu_alert(f"补采失败！连续3次尝试仍未恢复数据完整性。\n请检查新闻服务状态。", title="🚨 新闻采集严重异常")
        else:
            logger.info(f"News integrity OK: {integrity['current_count']} articles")
            logger.info(f"Latest news: {integrity['latest_news_time']}")
        
        # 等待到首次运行时间
        self.wait_until_first_run()
        
        # 主循环
        consecutive_failures = 0  # 连续失败计数
        
        while self.running:
            try:
                # 执行采集
                result = self.collect_news()
                
                if result['success']:
                    logger.info(f"Collection success: {result['saved']} articles")
                    consecutive_failures = 0  # 重置失败计数
                else:
                    logger.error(f"Collection failed: {result.get('error', 'unknown')}")
                    consecutive_failures += 1
                    
                    # 连续3次失败发送告警
                    if consecutive_failures >= 3:
                        log_to_db("news_collector", "CRITICAL", "Consecutive failures", 
                                 f"{consecutive_failures} failures, last error: {result.get('error', 'unknown')}")
                        send_feishu_alert(
                            f"连续{consecutive_failures}次新闻采集失败！\n最后错误: {result.get('error', 'unknown')}\n时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                            title="🚨 新闻采集连续失败"
                        )
                        # 不清零，继续计数，但降低告警频率
                
                # 等待下次采集
                logger.info(f"Wait {self.interval_minutes} minutes for next collection...")
                time.sleep(self.interval_minutes * 60)
                
            except Exception as e:
                logger.error(f"Service error: {e}")
                consecutive_failures += 1
                
                # 连续3次异常发送告警
                if consecutive_failures >= 3:
                    log_to_db("news_collector", "CRITICAL", "Service consecutive errors", str(e))
                    send_feishu_alert(
                        f"新闻服务连续异常！\n错误: {str(e)}\n时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                        title="🚨 新闻服务异常"
                    )
                    consecutive_failures = 0
                
                logger.info("Retry in 5 seconds...")
                time.sleep(5)
    
    def stop(self):
        """停止服务"""
        logger.info("Stopping news collector service...")
        self.running = False


def run_once():
    """执行一次采集（用于测试）"""
    service = NewsCollectorService()
    result = service.collect_news()
    print(f"\n结果: {result}")
    return result


def main():
    """主函数"""
    import signal
    
    service = NewsCollectorService()
    
    # 信号处理
    def signal_handler(signum, frame):
        logger.info(f"Received signal {signum}, stopping...")
        service.stop()
        sys.exit(0)
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # 启动服务
    try:
        service.run()
    except KeyboardInterrupt:
        logger.info("User interrupted, stopping service")
        service.stop()


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1 and sys.argv[1] == "once":
        # 测试模式：执行一次
        run_once()
    else:
        # 守护模式：持续运行
        main()
