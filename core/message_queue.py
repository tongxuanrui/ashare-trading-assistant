"""
消息队列系统 - 用于新闻推送

生产者（新闻服务）将消息存入队列
消费者（Agent）从队列读取并发送
"""

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional
from dataclasses import dataclass, asdict
from contextlib import contextmanager

# 队列数据库路径 - 使用D盘
QUEUE_DB_PATH = Path("./data/message_queue.db")
QUEUE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)

# 线程本地存储
_local = threading.local()


def _get_conn():
    """获取数据库连接（线程安全）"""
    if not hasattr(_local, 'conn') or _local.conn is None:
        conn = sqlite3.connect(str(QUEUE_DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        _local.conn = conn
        _init_tables(conn)
    return _local.conn


def _init_tables(conn: sqlite3.Connection):
    """初始化队列表"""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS message_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
            processed_at TEXT,
            status TEXT NOT NULL DEFAULT 'pending',  -- pending / processing / sent / failed
            
            -- 消息内容
            msg_type TEXT NOT NULL,  -- news / alert / report
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            
            -- 元数据
            source TEXT,
            impact_score INTEGER,
            related_stocks TEXT,  -- JSON array
            extra_data TEXT,  -- JSON object
            
            -- 处理信息
            error_msg TEXT,
            retry_count INTEGER DEFAULT 0
        );
        
        CREATE INDEX IF NOT EXISTS idx_status ON message_queue(status);
        CREATE INDEX IF NOT EXISTS idx_created ON message_queue(created_at);
        
        -- 清理已发送的过期消息（保留7天）
        DELETE FROM message_queue 
        WHERE status = 'sent' 
        AND created_at < datetime('now', '-7 days');
    """)
    conn.commit()


@contextmanager
def _get_cursor():
    """获取游标上下文"""
    conn = _get_conn()
    cursor = conn.cursor()
    try:
        yield cursor
        conn.commit()
    except Exception:
        conn.rollback()
        raise


@dataclass
class QueueMessage:
    """队列消息"""
    id: Optional[int] = None
    created_at: Optional[str] = None
    processed_at: Optional[str] = None
    status: str = 'pending'
    msg_type: str = 'news'
    title: str = ''
    content: str = ''
    source: str = ''
    impact_score: int = 0
    related_stocks: List[str] = None
    extra_data: Dict = None
    error_msg: str = ''
    retry_count: int = 0
    
    def __post_init__(self):
        if self.related_stocks is None:
            self.related_stocks = []
        if self.extra_data is None:
            self.extra_data = {}


def enqueue(
    title: str,
    content: str,
    msg_type: str = 'news',
    source: str = '',
    impact_score: int = 0,
    related_stocks: List[str] = None,
    extra_data: Dict = None
) -> int:
    """
    将消息加入队列（生产者调用）
    
    Args:
        title: 消息标题
        content: 消息内容
        msg_type: 消息类型 (news/alert/report)
        source: 来源
        impact_score: 影响力分数
        related_stocks: 相关股票列表
        extra_data: 额外数据
        
    Returns:
        消息ID
    """
    with _get_cursor() as cursor:
        cursor.execute("""
            INSERT INTO message_queue 
            (msg_type, title, content, source, impact_score, related_stocks, extra_data)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            msg_type,
            title,
            content,
            source,
            impact_score,
            json.dumps(related_stocks or [], ensure_ascii=False),
            json.dumps(extra_data or {}, ensure_ascii=False)
        ))
        return cursor.lastrowid


def dequeue(limit: int = 10) -> List[QueueMessage]:
    """
    从队列获取待处理消息（消费者调用）
    
    Args:
        limit: 最多获取多少条
        
    Returns:
        消息列表
    """
    with _get_cursor() as cursor:
        # 获取待处理消息
        cursor.execute("""
            SELECT * FROM message_queue 
            WHERE status = 'pending'
            AND retry_count < 3
            ORDER BY created_at ASC
            LIMIT ?
        """, (limit,))
        
        rows = cursor.fetchall()
        messages = []
        
        for row in rows:
            msg = QueueMessage(
                id=row['id'],
                created_at=row['created_at'],
                processed_at=row['processed_at'],
                status=row['status'],
                msg_type=row['msg_type'],
                title=row['title'],
                content=row['content'],
                source=row['source'],
                impact_score=row['impact_score'],
                related_stocks=json.loads(row['related_stocks'] or '[]'),
                extra_data=json.loads(row['extra_data'] or '{}'),
                error_msg=row['error_msg'] or '',
                retry_count=row['retry_count'] or 0
            )
            messages.append(msg)
            
            # 标记为处理中
            cursor.execute("""
                UPDATE message_queue 
                SET status = 'processing', processed_at = datetime('now','localtime')
                WHERE id = ?
            """, (msg.id,))
        
        return messages


def mark_sent(message_id: int):
    """标记消息为已发送"""
    with _get_cursor() as cursor:
        cursor.execute("""
            UPDATE message_queue 
            SET status = 'sent', processed_at = datetime('now','localtime')
            WHERE id = ?
        """, (message_id,))


def mark_failed(message_id: int, error: str):
    """标记消息为发送失败"""
    with _get_cursor() as cursor:
        cursor.execute("""
            UPDATE message_queue 
            SET status = 'failed', error_msg = ?, retry_count = retry_count + 1
            WHERE id = ?
        """, (error, message_id))


def get_pending_count() -> int:
    """获取待处理消息数量"""
    with _get_cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM message_queue WHERE status = 'pending'")
        return cursor.fetchone()[0]


def get_stats() -> Dict:
    """获取队列统计信息"""
    with _get_cursor() as cursor:
        cursor.execute("""
            SELECT 
                status,
                COUNT(*) as count
            FROM message_queue
            GROUP BY status
        """)
        stats = {row['status']: row['count'] for row in cursor.fetchall()}
        
        # 今日消息
        cursor.execute("""
            SELECT COUNT(*) FROM message_queue 
            WHERE created_at >= date('now')
        """)
        stats['today_total'] = cursor.fetchone()[0]
        
        return stats


def clear_old_messages(days: int = 7):
    """清理旧消息"""
    with _get_cursor() as cursor:
        cursor.execute("""
            DELETE FROM message_queue 
            WHERE created_at < datetime('now', '-? days')
        """, (days,))
        return cursor.rowcount


# ============ 便捷函数 ============

def enqueue_news(title: str, content: str, source: str = '', 
                 impact_score: int = 0, related_stocks: List[str] = None) -> int:
    """快捷添加新闻消息"""
    return enqueue(
        title=title,
        content=content,
        msg_type='news',
        source=source,
        impact_score=impact_score,
        related_stocks=related_stocks
    )


def enqueue_alert(title: str, content: str, related_stocks: List[str] = None) -> int:
    """快捷添加预警消息"""
    return enqueue(
        title=title,
        content=content,
        msg_type='alert',
        impact_score=80,  # 预警默认高分
        related_stocks=related_stocks
    )


def enqueue_report(title: str, content: str, extra_data: Dict = None) -> int:
    """快捷添加报告消息"""
    return enqueue(
        title=title,
        content=content,
        msg_type='report',
        impact_score=60,
        extra_data=extra_data
    )
