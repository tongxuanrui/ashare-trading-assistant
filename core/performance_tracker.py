"""
性能追踪器
第四轮改造 - 追踪我的分析性能

功能：
1. 追踪每次分析的准确性
2. 记录响应时间
3. 生成性能报告
4. 识别改进点
"""
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from contextlib import contextmanager

class PerformanceTracker:
    """性能追踪器 - 追踪我的表现"""
    
    def __init__(self, db_path: str = './data/openclaw.db'):
        self.db_path = db_path
        self._init_db()
    
    def _init_db(self):
        """初始化性能数据库"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # 性能记录表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS performance_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
                operation_type TEXT,        -- 操作类型: analysis/query/decision
                operation_name TEXT,        -- 操作名称
                input_size INTEGER,         -- 输入数据量
                response_time_ms INTEGER,   -- 响应时间(毫秒)
                success INTEGER,            -- 是否成功
                error_type TEXT,            -- 错误类型
                accuracy_score REAL,        -- 准确性评分
                user_feedback TEXT,         -- 用户反馈
                
                -- 资源使用
                memory_usage_mb REAL,       -- 内存使用
                cpu_usage_percent REAL,     -- CPU使用
                
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # 创建索引
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_perf_time ON performance_logs(timestamp)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_perf_type ON performance_logs(operation_type)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_perf_success ON performance_logs(success)')
        
        conn.commit()
        conn.close()
    
    @contextmanager
    def track_operation(self, operation_type: str, operation_name: str, input_size: int = 0):
        """上下文管理器 - 追踪操作性能"""
        start_time = time.time()
        success = True
        error_type = None
        
        try:
            yield self
        except Exception as e:
            success = False
            error_type = type(e).__name__
            raise
        finally:
            end_time = time.time()
            response_time_ms = int((end_time - start_time) * 1000)
            
            self.log_performance(
                operation_type=operation_type,
                operation_name=operation_name,
                input_size=input_size,
                response_time_ms=response_time_ms,
                success=success,
                error_type=error_type
            )
    
    def log_performance(self,
                       operation_type: str,
                       operation_name: str,
                       input_size: int = 0,
                       response_time_ms: int = 0,
                       success: bool = True,
                       error_type: str = None,
                       accuracy_score: float = None,
                       user_feedback: str = None) -> bool:
        """记录性能日志"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                INSERT INTO performance_logs 
                (operation_type, operation_name, input_size, response_time_ms,
                 success, error_type, accuracy_score, user_feedback)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                operation_type, operation_name, input_size, response_time_ms,
                1 if success else 0, error_type, accuracy_score, user_feedback
            ))
            
            conn.commit()
            conn.close()
            
            # 如果响应时间过长，记录警告
            if response_time_ms > 5000:  # 5秒
                print('[Performance] 警告: %s 响应时间 %dms 过长' % (operation_name, response_time_ms))
            
            return True
            
        except Exception as e:
            print('[Performance] 记录日志失败: %s' % e)
            return False
    
    def get_performance_report(self, days: int = 7) -> Dict:
        """生成性能报告"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            start_date = (datetime.now() - timedelta(days=days)).isoformat()
            
            # 总体统计
            cursor.execute('''
                SELECT 
                    COUNT(*) as total,
                    SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END) as success_count,
                    AVG(response_time_ms) as avg_time,
                    MAX(response_time_ms) as max_time,
                    AVG(accuracy_score) as avg_accuracy
                FROM performance_logs
                WHERE timestamp >= ?
            ''', (start_date,))
            
            total, success_count, avg_time, max_time, avg_accuracy = cursor.fetchone()
            
            # 按操作类型统计
            cursor.execute('''
                SELECT operation_type,
                       COUNT(*) as count,
                       AVG(response_time_ms) as avg_time,
                       SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END) * 100.0 / COUNT(*) as success_rate
                FROM performance_logs
                WHERE timestamp >= ?
                GROUP BY operation_type
            ''', (start_date,))
            
            by_type = cursor.fetchall()
            
            # 错误统计
            cursor.execute('''
                SELECT error_type, COUNT(*) as count
                FROM performance_logs
                WHERE timestamp >= ? AND success = 0 AND error_type IS NOT NULL
                GROUP BY error_type
                ORDER BY count DESC
                LIMIT 5
            ''', (start_date,))
            
            errors = cursor.fetchall()
            
            conn.close()
            
            report = {
                'period': '%d days' % days,
                'total_operations': total or 0,
                'success_count': success_count or 0,
                'success_rate': (success_count / total * 100) if total > 0 else 0,
                'average_response_time': round(avg_time, 2) if avg_time else 0,
                'max_response_time': max_time or 0,
                'average_accuracy': round(avg_accuracy, 2) if avg_accuracy else 0,
                'by_operation_type': [
                    {'type': t, 'count': c, 'avg_time': round(a, 2), 'success_rate': round(s, 2)}
                    for t, c, a, s in by_type
                ],
                'top_errors': [{'type': e[0], 'count': e[1]} for e in errors]
            }
            
            return report
            
        except Exception as e:
            print('[Performance] 生成报告失败: %s' % e)
            return {}
    
    def get_slow_operations(self, threshold_ms: int = 3000, limit: int = 10) -> List[Dict]:
        """获取慢操作"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT timestamp, operation_type, operation_name, 
                       response_time_ms, input_size
                FROM performance_logs
                WHERE response_time_ms > ?
                ORDER BY response_time_ms DESC
                LIMIT ?
            ''', (threshold_ms, limit))
            
            rows = cursor.fetchall()
            conn.close()
            
            return [
                {
                    'timestamp': r[0],
                    'type': r[1],
                    'name': r[2],
                    'response_time': r[3],
                    'input_size': r[4]
                }
                for r in rows
            ]
            
        except Exception as e:
            print('[Performance] 查询慢操作失败: %s' % e)
            return []
    
    def record_user_feedback(self, operation_id: int, feedback: str, accuracy: float = None) -> bool:
        """记录用户反馈"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                UPDATE performance_logs 
                SET user_feedback = ?, accuracy_score = ?
                WHERE id = ?
            ''', (feedback, accuracy, operation_id))
            
            conn.commit()
            conn.close()
            return True
            
        except Exception as e:
            print('[Performance] 记录反馈失败: %s' % e)
            return False

# 全局实例
performance_tracker = PerformanceTracker()
