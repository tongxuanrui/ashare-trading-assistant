# -*- coding: utf-8 -*-
"""
Mem0 风格智能记忆管理模块
优化长期记忆，减少token消耗
"""
import sqlite3
import json
import hashlib
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Any
from dataclasses import dataclass, asdict
import numpy as np

@dataclass
class MemoryEntry:
    """记忆条目"""
    id: str
    content: str
    category: str  # user_preference, decision, lesson, fact
    importance: float  # 0-1
    timestamp: datetime
    access_count: int
    last_accessed: datetime
    metadata: Dict[str, Any]
    
    def to_dict(self) -> Dict:
        return {
            'id': self.id,
            'content': self.content,
            'category': self.category,
            'importance': self.importance,
            'timestamp': self.timestamp.isoformat(),
            'access_count': self.access_count,
            'last_accessed': self.last_accessed.isoformat(),
            'metadata': json.dumps(self.metadata)
        }

class SmartMemory:
    """
    智能记忆管理器
    
    特性：
    - 自动压缩：提取关键信息，去除冗余
    - 智能检索：基于重要性+时间+访问频率
    - 分层存储：工作记忆/短期记忆/长期记忆
    - 自适应：自动清理低价值记忆
    """
    
    def __init__(self, db_path: str = 'data/smart_memory.db'):
        self.db_path = db_path
        self._init_db()
        
        # 配置
        self.working_memory_size = 10  # 工作记忆容量
        self.short_term_days = 7       # 短期记忆保留天数
        self.long_term_threshold = 0.7 # 长期记忆重要性阈值
        self.max_memories = 1000       # 最大记忆数
    
    def _init_db(self):
        """初始化数据库"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                content TEXT NOT NULL,
                category TEXT DEFAULT 'fact',
                importance REAL DEFAULT 0.5,
                timestamp TEXT,
                access_count INTEGER DEFAULT 0,
                last_accessed TEXT,
                metadata TEXT
            )
        ''')
        
        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_category ON memories(category)
        ''')
        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_importance ON memories(importance)
        ''')
        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_timestamp ON memories(timestamp)
        ''')
        
        conn.commit()
        conn.close()
    
    def add(self, content: str, category: str = 'fact', 
            importance: float = 0.5, metadata: Dict = None) -> str:
        """
        添加记忆
        
        Args:
            content: 记忆内容
            category: 类别 (user_preference, decision, lesson, fact)
            importance: 重要性 0-1
            metadata: 额外元数据
        """
        # 生成唯一ID
        memory_id = hashlib.md5(f"{content}{datetime.now()}".encode()).hexdigest()[:16]
        
        entry = MemoryEntry(
            id=memory_id,
            content=self._compress(content),
            category=category,
            importance=importance,
            timestamp=datetime.now(),
            access_count=0,
            last_accessed=datetime.now(),
            metadata=metadata or {}
        )
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT OR REPLACE INTO memories 
            (id, content, category, importance, timestamp, access_count, last_accessed, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            entry.id, entry.content, entry.category, entry.importance,
            entry.timestamp.isoformat(), entry.access_count,
            entry.last_accessed.isoformat(), json.dumps(entry.metadata)
        ))
        
        conn.commit()
        conn.close()
        
        # 自动清理
        self._auto_cleanup()
        
        return memory_id
    
    def search(self, query: str, category: str = None, 
               limit: int = 5) -> List[MemoryEntry]:
        """
        智能搜索记忆
        
        排序算法：
        - 相关性（关键词匹配）
        - 重要性
        - 时效性（越近越好）
        - 访问频率
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        if category:
            cursor.execute('''
                SELECT * FROM memories WHERE category = ?
            ''', (category,))
        else:
            cursor.execute('SELECT * FROM memories')
        
        rows = cursor.fetchall()
        conn.close()
        
        memories = []
        for row in rows:
            entry = MemoryEntry(
                id=row[0],
                content=row[1],
                category=row[2],
                importance=row[3],
                timestamp=datetime.fromisoformat(row[4]),
                access_count=row[5],
                last_accessed=datetime.fromisoformat(row[6]),
                metadata=json.loads(row[7])
            )
            
            # 计算相关性分数
            score = self._calculate_relevance(entry, query)
            memories.append((entry, score))
        
        # 按分数排序
        memories.sort(key=lambda x: x[1], reverse=True)
        
        # 更新访问计数
        for entry, _ in memories[:limit]:
            self._update_access(entry.id)
        
        return [entry for entry, _ in memories[:limit]]
    
    def get_working_memory(self) -> List[MemoryEntry]:
        """获取工作记忆（最相关、最近使用的）"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # 最近7天内访问过的，按重要性排序
        week_ago = (datetime.now() - timedelta(days=7)).isoformat()
        
        cursor.execute('''
            SELECT * FROM memories 
            WHERE last_accessed > ?
            ORDER BY importance DESC, access_count DESC
            LIMIT ?
        ''', (week_ago, self.working_memory_size))
        
        rows = cursor.fetchall()
        conn.close()
        
        return [self._row_to_entry(row) for row in rows]
    
    def get_context_for_llm(self, query: str = None, max_tokens: int = 2000) -> str:
        """
        为LLM生成优化后的上下文
        
        策略：
        1. 工作记忆（高优先级）
        2. 相关记忆（基于查询）
        3. 重要长期记忆
        """
        context_parts = []
        total_chars = 0
        
        # 1. 工作记忆
        working = self.get_working_memory()
        for entry in working:
            text = f"[{entry.category}] {entry.content}\n"
            if total_chars + len(text) < max_tokens * 4:  # 粗略估计
                context_parts.append(text)
                total_chars += len(text)
        
        # 2. 如果提供了查询，添加相关记忆
        if query:
            related = self.search(query, limit=3)
            for entry in related:
                if entry not in working:
                    text = f"[{entry.category}] {entry.content}\n"
                    if total_chars + len(text) < max_tokens * 4:
                        context_parts.append(text)
                        total_chars += len(text)
        
        return "\n".join(context_parts)
    
    def _compress(self, content: str) -> str:
        """压缩记忆内容，提取关键信息"""
        # 简单压缩：去除多余空格，限制长度
        compressed = " ".join(content.split())
        if len(compressed) > 500:
            compressed = compressed[:497] + "..."
        return compressed
    
    def _calculate_relevance(self, entry: MemoryEntry, query: str) -> float:
        """计算记忆与查询的相关性分数"""
        score = 0.0
        
        # 关键词匹配
        query_words = set(query.lower().split())
        content_words = set(entry.content.lower().split())
        overlap = len(query_words & content_words)
        score += overlap * 0.3
        
        # 重要性
        score += entry.importance * 0.3
        
        # 时效性（越近越好）
        days_old = (datetime.now() - entry.timestamp).days
        recency_score = max(0, 1 - days_old / 30)  # 30天内满分
        score += recency_score * 0.2
        
        # 访问频率
        freq_score = min(entry.access_count / 10, 1.0)  # 最多10次访问满分
        score += freq_score * 0.2
        
        return score
    
    def _update_access(self, memory_id: str):
        """更新访问计数"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE memories 
            SET access_count = access_count + 1, last_accessed = ?
            WHERE id = ?
        ''', (datetime.now().isoformat(), memory_id))
        conn.commit()
        conn.close()
    
    def _auto_cleanup(self):
        """自动清理低价值记忆"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # 删除超过最大数量的低重要性记忆
        cursor.execute('SELECT COUNT(*) FROM memories')
        count = cursor.fetchone()[0]
        
        if count > self.max_memories:
            # 删除最旧的低重要性记忆
            month_ago = (datetime.now() - timedelta(days=30)).isoformat()
            cursor.execute('''
                DELETE FROM memories 
                WHERE timestamp < ? AND importance < 0.3 AND access_count < 3
            ''', (month_ago,))
            
            deleted = cursor.rowcount
            conn.commit()
            if deleted > 0:
                print(f"[Mem0] 清理了 {deleted} 条低价值记忆")
        
        conn.close()
    
    def _row_to_entry(self, row) -> MemoryEntry:
        """数据库行转MemoryEntry"""
        return MemoryEntry(
            id=row[0],
            content=row[1],
            category=row[2],
            importance=row[3],
            timestamp=datetime.fromisoformat(row[4]),
            access_count=row[5],
            last_accessed=datetime.fromisoformat(row[6]),
            metadata=json.loads(row[7])
        )


# ============ 便捷函数 ============

_memory_instance = None

def get_memory() -> SmartMemory:
    """获取全局记忆实例"""
    global _memory_instance
    if _memory_instance is None:
        _memory_instance = SmartMemory()
    return _memory_instance

def remember(content: str, category: str = 'fact', importance: float = 0.5):
    """快速添加记忆"""
    return get_memory().add(content, category, importance)

def recall(query: str, limit: int = 5):
    """快速搜索记忆"""
    return get_memory().search(query, limit=limit)

def get_context(query: str = None, max_tokens: int = 2000):
    """获取LLM上下文"""
    return get_memory().get_context_for_llm(query, max_tokens)
