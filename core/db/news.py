"""
数据库子模块 - news
从 core/database.py 拆分而来
"""

import logging

logger = logging.getLogger("core.db.news")

from core.db.connection import get_conn, _get_conn
from datetime import datetime, timedelta


def save_news_batch(news_list: list) -> dict:
    """批量保存新闻到 news_records 表（统一存储）
    
    Args:
        news_list: 新闻字典列表，必须包含 source/title，推荐包含 source_id/publish_time
        
    Returns:
        dict: {"saved": int, "skipped": int, "errors": list}
    """
    if not news_list:
        return {"saved": 0, "skipped": 0, "errors": []}
    
    saved, skipped, errors = 0, 0, []
    with get_conn() as conn:
        for news in news_list:
            try:
                # 验证必填字段
                title = (news.get('title') or '').strip()
                source = (news.get('source') or '').strip()
                if not title or not source:
                    skipped += 1
                    continue
                
                # source_id 去重键：优先用源站ID，其次用 MD5(source:title)
                source_id = news.get('source_id') or ''
                if not source_id:
                    import hashlib
                    source_id = hashlib.md5(f"{source}:{title}".encode()).hexdigest()[:16]
                
                # publish_time：必须来自源站，禁止 fallback 到 datetime.now()
                publish_time = news.get('publish_time') or news.get('pub_time') or ''
                
                conn.execute(
                    """INSERT INTO news_records 
                       (source, source_id, title, content, url, publish_time,
                        impact_score, sentiment, category, related_stocks, 
                        related_sectors, keywords)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(source, source_id) DO UPDATE SET
                           impact_score = MAX(excluded.impact_score, news_records.impact_score),
                           related_stocks = COALESCE(NULLIF(excluded.related_stocks, ''), news_records.related_stocks),
                           related_sectors = COALESCE(NULLIF(excluded.related_sectors, ''), news_records.related_sectors)
                    """,
                    (source, source_id, title,
                     news.get('content', ''), news.get('url', ''),
                     publish_time,
                     news.get('impact_score', 0),
                     news.get('sentiment', 'neutral'),
                     news.get('category', ''),
                     news.get('related_stocks') or news.get('related_codes', ''),
                     news.get('related_sectors', ''),
                     news.get('keywords', ''))
                )
                saved += 1
            except Exception as e:
                errors.append(f"{(news.get('title') or '')[:30]}: {e}")
    
    if errors:
        import logging
        logging.getLogger(__name__).warning(f"save_news_batch: {saved} saved, {len(errors)} errors: {errors[:3]}")
    
    return {"saved": saved, "skipped": skipped, "errors": errors}

def get_high_impact_news(min_score: int = 60, hours: int = 24) -> list:
    """获取高影响新闻（统一从 news_records 读取）"""
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT * FROM news_records 
               WHERE impact_score >= ? 
               AND (publish_time >= datetime('now', ? || ' hours') 
                    OR crawl_time >= datetime('now', ? || ' hours'))
               ORDER BY impact_score DESC, publish_time DESC""",
            (min_score, f'-{int(hours)}', f'-{int(hours)}')
        ).fetchall()
        return [dict(r) for r in rows]

def query_news(keyword: str = None, sentiment: str = None, limit: int = 50) -> list:
    """查询新闻（统一从 news_records 读取）"""
    with get_conn() as conn:
        sql = "SELECT * FROM news_records WHERE 1=1"
        params = []
        if keyword:
            sql += " AND (title LIKE ? OR content LIKE ?)"
            params.extend([f'%{keyword}%', f'%{keyword}%'])
        if sentiment:
            sql += " AND sentiment=?"
            params.append(sentiment)
        sql += " ORDER BY COALESCE(publish_time, crawl_time) DESC LIMIT ?"
        params.append(limit)
        
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

def get_recent_news(hours: int = 24, limit: int = 100, unpushed_only: bool = False) -> list:
    """获取最近的新闻（统一从 news_records 读取）
    
    Args:
        hours: 查询最近几小时的新闻
        limit: 返回条数限制
        unpushed_only: 是否只返回未推送的新闻
    """
    with get_conn() as conn:
        hours_param = f'-{int(hours)}'
        
        if unpushed_only:
            # 只返回未推送的新闻（通过news_push_log判断）
            rows = conn.execute(
                """SELECT n.* FROM news_records n
                   WHERE (n.crawl_time >= datetime('now', ? || ' hours')
                          OR n.publish_time >= datetime('now', ? || ' hours'))
                   AND n.is_pushed = 0
                   AND NOT EXISTS (
                       SELECT 1 FROM news_push_log p 
                       WHERE p.news_id = n.id AND p.success = 1
                   )
                   ORDER BY COALESCE(n.publish_time, n.crawl_time) DESC
                   LIMIT ?""",
                (hours_param, hours_param, limit)
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM news_records 
                   WHERE crawl_time >= datetime('now', ? || ' hours')
                      OR publish_time >= datetime('now', ? || ' hours')
                   ORDER BY COALESCE(publish_time, crawl_time) DESC
                   LIMIT ?""",
                (hours_param, hours_param, limit)
            ).fetchall()
        return [dict(r) for r in rows]

def is_news_pushed_to_target(news_id: int, target_id: str) -> bool:
    """检查新闻是否已推送到指定目标"""
    with get_conn() as conn:
        row = conn.execute(
            """SELECT 1 FROM news_push_log 
               WHERE news_id = ? AND target_id = ? AND success = 1""",
            (news_id, target_id)
        ).fetchone()
        return row is not None

def log_news_push(news_id: int, target_id: str, success: bool, error_msg: str = None) -> bool:
    """记录新闻推送日志
    
    Args:
        news_id: 新闻ID
        target_id: 推送目标ID
        success: 是否成功
        error_msg: 错误信息（可选）
    
    Returns:
        bool: 是否成功记录
    """
    try:
        with get_conn() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO news_push_log 
                   (news_id, target_id, success, error_msg)
                   VALUES (?, ?, ?, ?)""",
                (news_id, target_id, 1 if success else 0, error_msg or '')
            )
            conn.commit()
            return True
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"log_news_push failed: {e}")
        return False

def get_unpushed_news_for_target(hours: int = 2, target_id: str = None, limit: int = 10) -> list:
    """获取指定目标未推送的新闻
    
    Args:
        hours: 查询最近几小时的新闻
        target_id: 目标ID（群/用户），为None时返回所有未推送的新闻
        limit: 返回条数限制
    
    Returns:
        list: 未推送的新闻列表
    """
    with get_conn() as conn:
        hours_param = f'-{int(hours)}'
        
        if target_id:
            # 查询该目标未推送的新闻
            rows = conn.execute(
                """SELECT n.* FROM news_records n
                   WHERE (n.crawl_time >= datetime('now', ? || ' hours')
                          OR n.publish_time >= datetime('now', ? || ' hours'))
                   AND n.impact_score >= 60
                   AND n.is_pushed = 0
                   AND NOT EXISTS (
                       SELECT 1 FROM news_push_log p 
                       WHERE p.news_id = n.id AND p.target_id = ? AND p.success = 1
                   )
                   ORDER BY n.impact_score DESC, COALESCE(n.publish_time, n.crawl_time) DESC
                   LIMIT ?""",
                (hours_param, hours_param, target_id, limit)
            ).fetchall()
        else:
            # 查询所有未推送的新闻
            rows = conn.execute(
                """SELECT * FROM news_records n
                   WHERE (n.crawl_time >= datetime('now', ? || ' hours')
                          OR n.publish_time >= datetime('now', ? || ' hours'))
                   AND n.impact_score >= 60
                   AND n.is_pushed = 0
                   AND NOT EXISTS (
                       SELECT 1 FROM news_push_log p 
                       WHERE p.news_id = n.id AND p.success = 1
                   )
                   ORDER BY n.impact_score DESC, COALESCE(n.publish_time, n.crawl_time) DESC
                   LIMIT ?""",
                (hours_param, hours_param, limit)
            ).fetchall()
        
        return [dict(r) for r in rows]
