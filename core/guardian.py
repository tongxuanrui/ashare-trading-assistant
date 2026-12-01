"""
Guardian监控系统
第四轮改造 - 自动降级/熔断/回滚

功能：
1. 监控系统健康状态
2. 自动检测异常
3. 触发降级/熔断
4. 自动恢复（条件允许时）

不改变现有核心文件，独立运行
"""
import sqlite3
import json
import time
import threading
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Callable
from enum import Enum

class SystemStatus(Enum):
    HEALTHY = "healthy"      # 健康
    DEGRADED = "degraded"    # 降级
    CIRCUIT_OPEN = "circuit_open"  # 熔断
    RECOVERING = "recovering"  # 恢复中

class Guardian:
    """Guardian监控系统 - 守护系统健康"""
    
    def __init__(self, db_path: str = './data/openclaw.db'):
        self.db_path = db_path
        self.status = SystemStatus.HEALTHY
        self.metrics = {}
        self.circuit_breakers = {}
        self.alerts = []
        self._init_db()
        
        # 监控配置
        self.config = {
            'cpu_threshold': 80,        # CPU阈值
            'memory_threshold': 85,     # 内存阈值
            'error_rate_threshold': 0.1,  # 错误率阈值
            'response_time_threshold': 5000,  # 响应时间阈值(ms)
            'circuit_break_threshold': 5,  # 熔断触发次数
            'recovery_interval': 60,    # 恢复检查间隔(秒)
        }
    
    def _init_db(self):
        """初始化监控数据库"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # 监控指标表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS guardian_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
                metric_type TEXT,           -- 指标类型
                metric_name TEXT,           -- 指标名称
                metric_value REAL,          -- 指标值
                threshold_value REAL,       -- 阈值
                status TEXT,                -- 状态: normal/warning/critical
                component TEXT              -- 所属组件
            )
        ''')
        
        # 熔断记录表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS circuit_breaker_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
                component TEXT,             -- 组件名称
                reason TEXT,                -- 熔断原因
                auto_recovered INTEGER,     -- 是否自动恢复
                recovered_at TEXT           -- 恢复时间
            )
        ''')
        
        # 告警记录表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS guardian_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
                alert_level TEXT,           -- 级别: info/warning/critical
                alert_type TEXT,            -- 类型
                message TEXT,               -- 告警内容
                component TEXT,             -- 组件
                resolved INTEGER DEFAULT 0, -- 是否已解决
                resolved_at TEXT            -- 解决时间
            )
        ''')
        
        conn.commit()
        conn.close()
    
    def record_metric(self, metric_type: str, metric_name: str, 
                     value: float, threshold: float = None,
                     component: str = 'system') -> bool:
        """记录监控指标"""
        try:
            # 判断状态
            status = 'normal'
            if threshold:
                if value > threshold * 1.2:
                    status = 'critical'
                elif value > threshold:
                    status = 'warning'
            
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                INSERT INTO guardian_metrics 
                (metric_type, metric_name, metric_value, threshold_value, status, component)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (metric_type, metric_name, value, threshold, status, component))
            
            conn.commit()
            conn.close()
            
            # 检查是否需要告警
            if status in ['warning', 'critical']:
                self._trigger_alert(metric_name, value, threshold, status, component)
            
            return True
            
        except Exception as e:
            print('[Guardian] 记录指标失败: %s' % e)
            return False
    
    def _trigger_alert(self, metric_name: str, value: float, 
                      threshold: float, status: str, component: str):
        """触发告警"""
        level = 'critical' if status == 'critical' else 'warning'
        message = '%s %s: %.2f (阈值: %.2f)' % (component, metric_name, value, threshold)
        
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                INSERT INTO guardian_alerts (alert_level, alert_type, message, component)
                VALUES (?, ?, ?, ?)
            ''', (level, metric_name, message, component))
            
            conn.commit()
            conn.close()
            
            print('[Guardian] 告警: %s' % message)
            
            # 如果是严重告警，考虑熔断
            if status == 'critical':
                self._check_circuit_breaker(component, metric_name)
                
        except Exception as e:
            print('[Guardian] 记录告警失败: %s' % e)
    
    def _check_circuit_breaker(self, component: str, reason: str):
        """检查是否需要熔断"""
        # 记录熔断
        if component not in self.circuit_breakers:
            self.circuit_breakers[component] = {'count': 0, 'last_time': None}
        
        self.circuit_breakers[component]['count'] += 1
        self.circuit_breakers[component]['last_time'] = datetime.now()
        
        # 触发熔断条件
        if self.circuit_breakers[component]['count'] >= self.config['circuit_break_threshold']:
            self._open_circuit(component, reason)
    
    def _open_circuit(self, component: str, reason: str):
        """打开熔断器"""
        self.status = SystemStatus.CIRCUIT_OPEN
        
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                INSERT INTO circuit_breaker_log (component, reason, auto_recovered)
                VALUES (?, ?, ?)
            ''', (component, reason, 0))
            
            conn.commit()
            conn.close()
            
            print('[Guardian] 熔断触发: %s - %s' % (component, reason))
            
            # 启动恢复检查
            self._start_recovery_check(component)
            
        except Exception as e:
            print('[Guardian] 记录熔断失败: %s' % e)
    
    def _start_recovery_check(self, component: str):
        """启动恢复检查"""
        def check_recovery():
            time.sleep(self.config['recovery_interval'])
            
            # 检查指标是否恢复正常
            if self._is_component_healthy(component):
                self._close_circuit(component)
        
        thread = threading.Thread(target=check_recovery)
        thread.daemon = True
        thread.start()
    
    def _is_component_healthy(self, component: str) -> bool:
        """检查组件是否健康"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 检查最近5分钟的指标
            check_time = (datetime.now() - timedelta(minutes=5)).isoformat()
            
            cursor.execute('''
                SELECT COUNT(*) FROM guardian_metrics
                WHERE component = ? AND timestamp > ? AND status = 'critical'
            ''', (component, check_time))
            
            critical_count = cursor.fetchone()[0]
            conn.close()
            
            return critical_count == 0
            
        except Exception as e:
            print('[Guardian] 健康检查失败: %s' % e)
            return False
    
    def _close_circuit(self, component: str):
        """关闭熔断器（恢复）"""
        self.status = SystemStatus.HEALTHY
        self.circuit_breakers[component]['count'] = 0
        
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                UPDATE circuit_breaker_log 
                SET auto_recovered = 1, recovered_at = ?
                WHERE component = ? AND recovered_at IS NULL
                ORDER BY timestamp DESC LIMIT 1
            ''', (datetime.now().isoformat(), component))
            
            conn.commit()
            conn.close()
            
            print('[Guardian] 熔断恢复: %s' % component)
            
        except Exception as e:
            print('[Guardian] 记录恢复失败: %s' % e)
    
    def get_system_status(self) -> Dict:
        """获取系统状态"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 最近1小时的关键指标
            check_time = (datetime.now() - timedelta(hours=1)).isoformat()
            
            cursor.execute('''
                SELECT metric_name, AVG(metric_value), MAX(status)
                FROM guardian_metrics
                WHERE timestamp > ?
                GROUP BY metric_name
            ''', (check_time,))
            
            metrics = cursor.fetchall()
            
            # 最近告警
            cursor.execute('''
                SELECT alert_level, alert_type, message, timestamp
                FROM guardian_alerts
                WHERE resolved = 0
                ORDER BY timestamp DESC LIMIT 5
            ''')
            
            alerts = cursor.fetchall()
            
            conn.close()
            
            return {
                'status': self.status.value,
                'metrics': {m[0]: {'avg': m[1], 'max_status': m[2]} for m in metrics},
                'active_alerts': [{'level': a[0], 'type': a[1], 'message': a[2], 'time': a[3]} for a in alerts],
                'circuit_breakers': self.circuit_breakers
            }
            
        except Exception as e:
            print('[Guardian] 获取状态失败: %s' % e)
            return {'status': 'unknown', 'error': str(e)}
    
    def check_health(self) -> bool:
        """健康检查"""
        return self.status in [SystemStatus.HEALTHY, SystemStatus.DEGRADED]

# 全局实例
guardian = Guardian()
