#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一心跳管理系统

- 心跳状态持久化到数据库
- 任务执行历史记录
- 支持多模块注册
- 失败重试机制
"""

import sys
sys.path.insert(0, '.')

import logging
import traceback
from datetime import datetime, timedelta
from typing import List, Dict, Callable, Optional, Any
from dataclasses import dataclass, asdict
from enum import Enum

from core.database import get_conn

logger = logging.getLogger("heartbeat.manager")


class TaskStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class HeartbeatTask:
    """心跳任务定义"""
    name: str                    # 任务名称
    handler: Callable            # 执行函数
    interval_minutes: int = 15   # 执行间隔（分钟）
    priority: int = 100          # 优先级（越小越优先）
    enabled: bool = True         # 是否启用
    last_run: Optional[datetime] = None
    last_status: Optional[str] = None
    last_error: Optional[str] = None
    
    def to_dict(self):
        return {
            'name': self.name,
            'interval_minutes': self.interval_minutes,
            'priority': self.priority,
            'enabled': self.enabled,
            'last_run': self.last_run.isoformat() if self.last_run else None,
            'last_status': self.last_status,
            'last_error': self.last_error,
        }


class HeartbeatManager:
    """
    统一心跳管理器
    
    功能：
    1. 任务注册和管理
    2. 执行历史记录到数据库
    3. 失败重试和告警
    4. 状态持久化
    """
    
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        self.tasks: Dict[str, HeartbeatTask] = {}
        self._initialized = True
        self._ensure_tables()
    
    def _ensure_tables(self):
        """确保数据库表存在"""
        with get_conn() as conn:
            conn.executescript("""
                -- 心跳任务注册表
                CREATE TABLE IF NOT EXISTS heartbeat_tasks (
                    name TEXT PRIMARY KEY,
                    interval_minutes INTEGER DEFAULT 15,
                    priority INTEGER DEFAULT 100,
                    enabled INTEGER DEFAULT 1,
                    created_at TEXT DEFAULT (datetime('now','localtime')),
                    updated_at TEXT DEFAULT (datetime('now','localtime'))
                );
                
                -- 心跳执行历史
                CREATE TABLE IF NOT EXISTS heartbeat_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_name TEXT NOT NULL,
                    started_at TEXT DEFAULT (datetime('now','localtime')),
                    ended_at TEXT,
                    status TEXT,  -- pending/running/success/failed/skipped
                    duration_ms INTEGER,
                    result TEXT,
                    error TEXT,
                    metadata TEXT  -- JSON格式额外信息
                );
                
                -- 心跳状态快照（用于恢复）
                CREATE TABLE IF NOT EXISTS heartbeat_state (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at TEXT DEFAULT (datetime('now','localtime'))
                );
                
                CREATE INDEX IF NOT EXISTS idx_history_task ON heartbeat_history(task_name);
                CREATE INDEX IF NOT EXISTS idx_history_time ON heartbeat_history(started_at);
            """)
    
    def register(self, name: str, handler: Callable, 
                 interval_minutes: int = 15, priority: int = 100) -> HeartbeatTask:
        """
        注册心跳任务
        
        Args:
            name: 任务唯一名称
            handler: 执行函数，返回 (success: bool, result: Any)
            interval_minutes: 执行间隔
            priority: 优先级（越小越优先）
        """
        if name in self.tasks:
            logger.warning(f"Task '{name}' already registered, updating")
        
        task = HeartbeatTask(
            name=name,
            handler=handler,
            interval_minutes=interval_minutes,
            priority=priority
        )
        self.tasks[name] = task
        
        # 持久化到数据库
        with get_conn() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO heartbeat_tasks 
                   (name, interval_minutes, priority, enabled, updated_at)
                   VALUES (?, ?, ?, 1, datetime('now','localtime'))""",
                (name, interval_minutes, priority)
            )
        
        logger.info(f"Registered heartbeat task: {name} (interval={interval_minutes}min, priority={priority})")
        return task
    
    def unregister(self, name: str):
        """注销任务"""
        if name in self.tasks:
            del self.tasks[name]
            with get_conn() as conn:
                conn.execute("DELETE FROM heartbeat_tasks WHERE name=?", (name,))
    
    def should_run(self, name: str) -> bool:
        """检查任务是否应该执行"""
        if name not in self.tasks:
            return False
        
        task = self.tasks[name]
        if not task.enabled:
            return False
        
        # 检查上次执行时间
        with get_conn() as conn:
            row = conn.execute(
                """SELECT started_at FROM heartbeat_history 
                   WHERE task_name=? AND status IN ('success', 'failed')
                   ORDER BY started_at DESC LIMIT 1""",
                (name,)
            ).fetchone()
        
        if row is None:
            return True  # 从未执行过
        
        last_run = datetime.fromisoformat(row[0])
        next_run = last_run + timedelta(minutes=task.interval_minutes)
        
        return datetime.now() >= next_run
    
    def run_task(self, name: str, force: bool = False) -> Dict[str, Any]:
        """
        执行单个任务
        
        Args:
            name: 任务名称
            force: 是否强制执行（忽略间隔）
            
        Returns:
            执行结果字典
        """
        if name not in self.tasks:
            return {'success': False, 'error': f'Task {name} not found'}
        
        task = self.tasks[name]
        
        if not force and not self.should_run(name):
            return {'success': True, 'status': 'skipped', 'reason': 'interval not reached'}
        
        # 记录开始
        with get_conn() as conn:
            cursor = conn.execute(
                """INSERT INTO heartbeat_history (task_name, status)
                   VALUES (?, 'running')""",
                (name,)
            )
            history_id = cursor.lastrowid
        
        start_time = datetime.now()
        task.last_run = start_time
        task.last_status = 'running'
        
        try:
            # 执行任务
            logger.info(f"Running task: {name}")
            result = task.handler()
            
            # 处理返回值
            if isinstance(result, tuple):
                success, data = result[0], result[1] if len(result) > 1 else None
            else:
                success, data = bool(result), result
            
            end_time = datetime.now()
            duration_ms = int((end_time - start_time).total_seconds() * 1000)
            
            status = 'success' if success else 'failed'
            task.last_status = status
            
            # 更新历史记录
            with get_conn() as conn:
                conn.execute(
                    """UPDATE heartbeat_history 
                       SET ended_at=?, status=?, duration_ms=?, result=?
                       WHERE id=?""",
                    (end_time.isoformat(), status, duration_ms, str(data)[:500], history_id)
                )
            
            logger.info(f"Task {name} completed: {status} ({duration_ms}ms)")
            
            return {
                'success': success,
                'status': status,
                'duration_ms': duration_ms,
                'result': data
            }
            
        except Exception as e:
            end_time = datetime.now()
            duration_ms = int((end_time - start_time).total_seconds() * 1000)
            error_msg = str(e)
            stack_trace = traceback.format_exc()
            
            task.last_status = 'failed'
            task.last_error = error_msg
            
            # 更新历史记录
            with get_conn() as conn:
                conn.execute(
                    """UPDATE heartbeat_history 
                       SET ended_at=?, status=?, duration_ms=?, error=?
                       WHERE id=?""",
                    (end_time.isoformat(), 'failed', duration_ms, 
                     f"{error_msg}\n{stack_trace}"[:1000], history_id)
                )
            
            logger.error(f"Task {name} failed: {error_msg}")
            
            return {
                'success': False,
                'status': 'failed',
                'duration_ms': duration_ms,
                'error': error_msg
            }
    
    def run_all(self, force: bool = False) -> Dict[str, Dict]:
        """
        执行所有到期任务
        
        Returns:
            {task_name: result_dict}
        """
        # 按优先级排序
        sorted_tasks = sorted(self.tasks.values(), key=lambda t: t.priority)
        
        results = {}
        for task in sorted_tasks:
            if task.enabled:
                result = self.run_task(task.name, force=force)
                results[task.name] = result
        
        return results
    
    def get_task_status(self, name: str = None) -> Dict:
        """获取任务状态"""
        if name:
            if name not in self.tasks:
                return {'error': 'Task not found'}
            return self.tasks[name].to_dict()
        
        return {name: task.to_dict() for name, task in self.tasks.items()}
    
    def get_history(self, name: str = None, limit: int = 10) -> List[Dict]:
        """获取执行历史"""
        with get_conn() as conn:
            if name:
                rows = conn.execute(
                    """SELECT task_name, started_at, ended_at, status, 
                              duration_ms, result, error
                       FROM heartbeat_history
                       WHERE task_name=?
                       ORDER BY started_at DESC LIMIT ?""",
                    (name, limit)
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT task_name, started_at, ended_at, status, 
                              duration_ms, result, error
                       FROM heartbeat_history
                       ORDER BY started_at DESC LIMIT ?""",
                    (limit,)
                ).fetchall()
        
        return [
            {
                'task_name': row[0],
                'started_at': row[1],
                'ended_at': row[2],
                'status': row[3],
                'duration_ms': row[4],
                'result': row[5],
                'error': row[6],
            }
            for row in rows
        ]
    
    def save_state(self, key: str, value: str):
        """保存状态到数据库"""
        with get_conn() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO heartbeat_state (key, value, updated_at)
                   VALUES (?, ?, datetime('now','localtime'))""",
                (key, value)
            )
    
    def load_state(self, key: str, default: str = None) -> Optional[str]:
        """从数据库加载状态"""
        with get_conn() as conn:
            row = conn.execute(
                "SELECT value FROM heartbeat_state WHERE key=?",
                (key,)
            ).fetchone()
        return row[0] if row else default


# 全局实例
_manager = None

def get_heartbeat_manager() -> HeartbeatManager:
    """获取心跳管理器单例"""
    global _manager
    if _manager is None:
        _manager = HeartbeatManager()
    return _manager


# 便捷函数
def register_task(name: str, handler: Callable, interval_minutes: int = 15, priority: int = 100):
    """注册心跳任务"""
    return get_heartbeat_manager().register(name, handler, interval_minutes, priority)

def run_task(name: str, force: bool = False):
    """执行单个任务"""
    return get_heartbeat_manager().run_task(name, force)

def run_all_tasks(force: bool = False):
    """执行所有任务"""
    return get_heartbeat_manager().run_all(force)

def get_task_history(name: str = None, limit: int = 10):
    """获取任务历史"""
    return get_heartbeat_manager().get_history(name, limit)


if __name__ == '__main__':
    # 测试
    def test_task():
        print("Test task running!")
        return True, "OK"
    
    def news_task():
        from core.heartbeat_news import check_and_format_news
        msgs = check_and_format_news()
        return len(msgs) > 0, msgs
    
    # 注册任务
    register_task("test", test_task, interval_minutes=1)
    register_task("news_check", news_task, interval_minutes=5)
    
    # 执行
    print("Running all tasks...")
    results = run_all_tasks(force=True)
    print("Results:", results)
    
    # 查看历史
    print("\nHistory:")
    for h in get_task_history(limit=5):
        print(f"  {h['task_name']}: {h['status']} ({h['duration_ms']}ms)")
