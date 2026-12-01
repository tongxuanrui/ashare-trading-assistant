"""
新闻数据存储模块

存储所有抓取的新闻，用于后续分析和验证
"""

import sqlite3
import json
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from dataclasses import dataclass, asdict
from core.database import get_conn


@dataclass
class NewsRecord:
    """新闻记录"""
    id: Optional[int] = None
    source: str = ""  # 来源: cls, eastmoney, ths
    source_id: str = ""  # 源站ID
    title: str = ""
    content: str = ""
    url: str = ""
    publish_time: str = ""  # 发布时间
    crawl_time: str = ""  # 抓取时间
    impact_score: int = 0  # 影响力评分
    sentiment: str = "neutral"  # 情绪: positive/negative/neutral
    category: str = ""  # 分类: policy/industry/company/market
    related_stocks: str = ""  # JSON数组 ["600010", "002261"]
    related_sectors: str = ""  # JSON数组 ["AI算力", "固态电池"]
    keywords: str = ""  # JSON数组
    is_pushed: int = 0  # 是否已推送
    push_time: Optional[str] = None
    
    # 验证字段（收盘后更新）
    verified: int = 0  # 是否已验证
    sector_performance_1h: Optional[str] = None  # 1小时后板块表现 JSON
    sector_performance_1d: Optional[str] = None  # 1天后板块表现 JSON
    stock_performance_1h: Optional[str] = None  # 1小时后个股表现 JSON
    stock_performance_1d: Optional[str] = None  # 1天后个股表现 JSON
    prediction_accuracy: Optional[float] = None  # 预测准确度 0-1
    
    # 人工反馈
    feedback_score: Optional[int] = None  # 用户反馈 1-5星
    feedback_note: Optional[str] = None  # 用户备注


class NewsStorage:
    """新闻存储管理"""
    
    def __init__(self):
        self._ensure_tables()
    
    def _ensure_tables(self):
        """确保表结构存在"""
        with get_conn() as conn:
            conn.executescript("""
                -- 新闻主表
                CREATE TABLE IF NOT EXISTS news_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,  -- cls, eastmoney, ths
                    source_id TEXT UNIQUE,  -- 源站唯一ID，防重复
                    title TEXT NOT NULL,
                    content TEXT,
                    url TEXT,
                    publish_time TEXT,  -- 新闻发布时间
                    crawl_time TEXT DEFAULT (datetime('now','localtime')),
                    impact_score INTEGER DEFAULT 0,
                    sentiment TEXT DEFAULT 'neutral',  -- positive/negative/neutral
                    category TEXT,  -- policy/industry/company/market
                    related_stocks TEXT,  -- JSON ["600010", "002261"]
                    related_sectors TEXT,  -- JSON ["AI算力", "固态电池"]
                    keywords TEXT,  -- JSON
                    is_pushed INTEGER DEFAULT 0,
                    push_time TEXT,
                    
                    -- 验证字段
                    verified INTEGER DEFAULT 0,
                    sector_performance_1h TEXT,  -- JSON {"AI算力": {"change": 2.5, "leading": "拓维信息"}}
                    sector_performance_1d TEXT,
                    stock_performance_1h TEXT,  -- JSON {"600010": {"change": 1.2, "volume_ratio": 1.5}}
                    stock_performance_1d TEXT,
                    prediction_accuracy REAL,  -- 0-1
                    
                    -- 反馈
                    feedback_score INTEGER,  -- 1-5星
                    feedback_note TEXT,
                    
                    -- 索引
                    UNIQUE(source, source_id)
                );
                
                CREATE INDEX IF NOT EXISTS idx_news_time ON news_records(crawl_time);
                CREATE INDEX IF NOT EXISTS idx_news_source ON news_records(source);
                CREATE INDEX IF NOT EXISTS idx_news_impact ON news_records(impact_score);
                CREATE INDEX IF NOT EXISTS idx_news_pushed ON news_records(is_pushed);
                CREATE INDEX IF NOT EXISTS idx_news_verified ON news_records(verified);
                
                -- 新闻-板块效果关联表（用于分析）
                CREATE TABLE IF NOT EXISTS news_sector_impact (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    news_id INTEGER NOT NULL,
                    sector_name TEXT NOT NULL,
                    time_frame TEXT NOT NULL,  -- 1h, 1d, 3d
                    sector_change REAL,  -- 板块涨跌幅
                    leading_stock TEXT,  -- 领涨股
                    leading_change REAL,  -- 领涨股涨幅
                    correlation_score REAL,  -- 关联度评分 0-1
                    FOREIGN KEY (news_id) REFERENCES news_records(id)
                );
                
                CREATE INDEX IF NOT EXISTS idx_nsi_news ON news_sector_impact(news_id);
                CREATE INDEX IF NOT EXISTS idx_nsi_sector ON news_sector_impact(sector_name);
                
                -- 评分参数调整记录表
                CREATE TABLE IF NOT EXISTS scoring_adjustments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    adjust_date TEXT DEFAULT (datetime('now','localtime')),
                    reason TEXT,
                    old_params TEXT,  -- JSON
                    new_params TEXT,  -- JSON
                    triggered_by TEXT,  -- 触发原因: manual/auto/analysis
                    performance_improvement REAL  -- 改进幅度
                );
            """)
    
    def save_news(self, news: NewsRecord) -> int:
        """保存新闻，如果已存在则更新"""
        with get_conn() as conn:
            cursor = conn.execute("""
                INSERT INTO news_records 
                (source, source_id, title, content, url, publish_time, 
                 impact_score, sentiment, category, related_stocks, 
                 related_sectors, keywords, is_pushed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, source_id) DO UPDATE SET
                    impact_score = excluded.impact_score,
                    related_stocks = excluded.related_stocks,
                    related_sectors = excluded.related_sectors,
                    keywords = excluded.keywords
                RETURNING id
            """, (
                news.source, news.source_id, news.title, news.content, 
                news.url, news.publish_time, news.impact_score,
                news.sentiment, news.category, news.related_stocks,
                news.related_sectors, news.keywords, news.is_pushed
            ))
            return cursor.fetchone()[0]
    
    def save_news_batch(self, news_list: List[NewsRecord]) -> List[int]:
        """批量保存新闻"""
        ids = []
        for news in news_list:
            try:
                nid = self.save_news(news)
                ids.append(nid)
            except Exception as e:
                print(f"保存新闻失败: {news.title[:30]}... {e}")
        return ids
    
    def get_news_by_id(self, news_id: int) -> Optional[NewsRecord]:
        """根据ID获取新闻"""
        with get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM news_records WHERE id = ?", (news_id,)
            ).fetchone()
            if row:
                return self._row_to_record(row)
            return None
    
    def get_unverified_news(self, hours: int = 24) -> List[NewsRecord]:
        """获取未验证的新闻（用于收盘后验证）"""
        with get_conn() as conn:
            rows = conn.execute("""
                SELECT * FROM news_records 
                WHERE verified = 0 
                AND crawl_time > datetime('now', ? || ' hours')
                ORDER BY crawl_time DESC
            """, (f'-{int(hours)}',)).fetchall()
            return [self._row_to_record(r) for r in rows]
    
    def get_news_by_sector(self, sector: str, days: int = 7) -> List[NewsRecord]:
        """获取某板块相关新闻"""
        with get_conn() as conn:
            rows = conn.execute("""
                SELECT * FROM news_records 
                WHERE related_sectors LIKE ?
                AND crawl_time > datetime('now', ? || ' days')
                ORDER BY impact_score DESC, crawl_time DESC
            """, (f'"%{sector}%"', f'-{int(days)}')).fetchall()
            return [self._row_to_record(r) for r in rows]
    
    def get_news_by_stock(self, stock_code: str, days: int = 7) -> List[NewsRecord]:
        """获取某股票相关新闻"""
        with get_conn() as conn:
            rows = conn.execute("""
                SELECT * FROM news_records 
                WHERE related_stocks LIKE ?
                AND crawl_time > datetime('now', ? || ' days')
                ORDER BY impact_score DESC, crawl_time DESC
            """, (f'%"{stock_code}"%', f'-{int(days)}')).fetchall()
            return [self._row_to_record(r) for r in rows]
    
    def mark_as_pushed(self, news_id: int):
        """标记新闻已推送"""
        with get_conn() as conn:
            conn.execute("""
                UPDATE news_records 
                SET is_pushed = 1, push_time = datetime('now','localtime')
                WHERE id = ?
            """, (news_id,))
    
    def verify_news_impact(self, news_id: int, 
                          sector_perf_1h: dict = None,
                          sector_perf_1d: dict = None,
                          stock_perf_1h: dict = None,
                          stock_perf_1d: dict = None,
                          accuracy: float = None):
        """验证新闻影响（收盘后调用）"""
        with get_conn() as conn:
            conn.execute("""
                UPDATE news_records 
                SET verified = 1,
                    sector_performance_1h = ?,
                    sector_performance_1d = ?,
                    stock_performance_1h = ?,
                    stock_performance_1d = ?,
                    prediction_accuracy = ?
                WHERE id = ?
            """, (
                json.dumps(sector_perf_1h) if sector_perf_1h else None,
                json.dumps(sector_perf_1d) if sector_perf_1d else None,
                json.dumps(stock_perf_1h) if stock_perf_1h else None,
                json.dumps(stock_perf_1d) if stock_perf_1d else None,
                accuracy,
                news_id
            ))
    
    def add_feedback(self, news_id: int, score: int, note: str = ""):
        """添加用户反馈"""
        with get_conn() as conn:
            conn.execute("""
                UPDATE news_records 
                SET feedback_score = ?, feedback_note = ?
                WHERE id = ?
            """, (score, note, news_id))
    
    def get_news_stats(self, days: int = 7) -> dict:
        """获取新闻统计"""
        with get_conn() as conn:
            days_param = f'-{int(days)} days'
            # 总量统计
            total = conn.execute("""
                SELECT COUNT(*) FROM news_records 
                WHERE crawl_time > datetime('now', ?)
            """, (days_param,)).fetchone()[0]
            
            # 来源分布
            sources = conn.execute("""
                SELECT source, COUNT(*) as cnt 
                FROM news_records 
                WHERE crawl_time > datetime('now', ?)
                GROUP BY source
            """, (days_param,)).fetchall()
            
            # 平均影响力
            avg_impact = conn.execute("""
                SELECT AVG(impact_score) FROM news_records 
                WHERE crawl_time > datetime('now', ?)
            """, (days_param,)).fetchone()[0] or 0
            
            # 已验证的新闻准确率
            verified = conn.execute("""
                SELECT COUNT(*), AVG(prediction_accuracy) 
                FROM news_records 
                WHERE verified = 1
                AND crawl_time > datetime('now', ?)
            """, (days_param,)).fetchone()
            
            return {
                "total": total,
                "sources": {r[0]: r[1] for r in sources},
                "avg_impact_score": round(avg_impact, 2),
                "verified_count": verified[0],
                "avg_accuracy": round(verified[1] or 0, 2)
            }
    
    def get_sector_impact_analysis(self, sector: str, days: int = 30) -> dict:
        """获取某板块的新闻影响分析"""
        with get_conn() as conn:
            # 该板块相关新闻
            rows = conn.execute("""
                SELECT impact_score, prediction_accuracy, sentiment
                FROM news_records 
                WHERE related_sectors LIKE ?
                AND verified = 1
                AND crawl_time > datetime('now', ? || ' days')
            """, (f'%"{sector}"%', f'-{int(days)}')).fetchall()
            
            if not rows:
                return {"message": "暂无验证数据"}
            
            high_impact = [r for r in rows if r[0] >= 70]
            accurate = [r for r in rows if r[1] and r[1] >= 0.6]
            
            return {
                "total_news": len(rows),
                "high_impact_news": len(high_impact),
                "accuracy_rate": round(len(accurate) / len(rows) * 100, 1) if rows else 0,
                "avg_impact_score": round(sum(r[0] for r in rows) / len(rows), 1),
                "suggestion": self._generate_suggestion(rows)
            }
    
    def _generate_suggestion(self, rows) -> str:
        """生成优化建议"""
        if not rows:
            return "数据不足"
        
        avg_accuracy = sum(r[1] or 0 for r in rows) / len(rows)
        
        if avg_accuracy >= 0.7:
            return "当前评分体系对该板块效果良好，保持现有参数"
        elif avg_accuracy >= 0.5:
            return "评分体系有改进空间，建议调整权重参数"
        else:
            return "评分体系与实际情况偏差较大，需要重新校准"
    
    def _row_to_record(self, row) -> NewsRecord:
        """数据库行转对象"""
        return NewsRecord(
            id=row['id'],
            source=row['source'],
            source_id=row['source_id'],
            title=row['title'],
            content=row['content'],
            url=row['url'],
            publish_time=row['publish_time'],
            crawl_time=row['crawl_time'],
            impact_score=row['impact_score'],
            sentiment=row['sentiment'],
            category=row['category'],
            related_stocks=row['related_stocks'],
            related_sectors=row['related_sectors'],
            keywords=row['keywords'],
            is_pushed=row['is_pushed'],
            push_time=row['push_time'],
            verified=row['verified'],
            sector_performance_1h=row['sector_performance_1h'],
            sector_performance_1d=row['sector_performance_1d'],
            stock_performance_1h=row['stock_performance_1h'],
            stock_performance_1d=row['stock_performance_1d'],
            prediction_accuracy=row['prediction_accuracy'],
            feedback_score=row['feedback_score'],
            feedback_note=row['feedback_note']
        )


# 全局实例
_news_storage = None

def get_news_storage() -> NewsStorage:
    """获取新闻存储实例"""
    global _news_storage
    if _news_storage is None:
        _news_storage = NewsStorage()
    return _news_storage


def store_news_batch(news_items: list) -> dict:
    """
    批量存储新闻（兼容旧接口）
    
    Args:
        news_items: 新闻列表，每个元素是dict或NewsItem对象
        
    Returns:
        {"saved": int, "duplicates": int, "errors": int}
    """
    from dataclasses import asdict
    
    storage = get_news_storage()
    
    saved = 0
    duplicates = 0
    errors = 0
    
    for item in news_items:
        try:
            # 处理NewsItem对象（从API返回）
            if hasattr(item, '__dataclass_fields__'):
                # dataclass 对象
                item_dict = asdict(item)
            elif hasattr(item, '__dict__'):
                item_dict = item.__dict__
            else:
                item_dict = item
            
            # 转换 related_stocks 列表为字符串
            related_stocks = item_dict.get('related_stocks', [])
            if isinstance(related_stocks, list):
                related_stocks = ','.join(related_stocks)
            
            # 转换 keywords 列表为字符串
            keywords = item_dict.get('keywords', [])
            if isinstance(keywords, list):
                keywords = ','.join(keywords)
            
            record = NewsRecord(
                id=None,
                source=item_dict.get('source', ''),
                source_id=item_dict.get('id', item_dict.get('source_id', '')),
                title=item_dict.get('title', ''),
                content=item_dict.get('content', ''),
                url=item_dict.get('url', ''),
                publish_time=item_dict.get('publish_time'),
                crawl_time=item_dict.get('crawl_time'),
                impact_score=item_dict.get('impact_score', 0),
                sentiment=item_dict.get('sentiment', 'neutral'),
                category=item_dict.get('category', ''),
                related_stocks=related_stocks,
                related_sectors=item_dict.get('related_sectors', ''),
                keywords=keywords,
                is_pushed=item_dict.get('is_pushed', 0),
                push_time=item_dict.get('push_time'),
                verified=item_dict.get('verified', 0),
                sector_performance_1h=item_dict.get('sector_performance_1h'),
                sector_performance_1d=item_dict.get('sector_performance_1d'),
                stock_performance_1h=item_dict.get('stock_performance_1h'),
                stock_performance_1d=item_dict.get('stock_performance_1d'),
                prediction_accuracy=item_dict.get('prediction_accuracy'),
                feedback_score=item_dict.get('feedback_score'),
                feedback_note=item_dict.get('feedback_note')
            )
            storage.save_news(record)
            saved += 1
        except sqlite3.IntegrityError:
            duplicates += 1
        except Exception as e:
            errors += 1
            print(f"[store_news_batch] 保存失败: {e}")
    
    return {"saved": saved, "duplicates": duplicates, "errors": errors}
