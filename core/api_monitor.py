#!/usr/bin/env python3
"""
API接口可用性监控模块
记录所有API调用，监控接口健康状态，异常时预警
"""
import sys
sys.path.insert(0, r'.')

import os
import json
import logging
import sqlite3
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass
from pathlib import Path

from core.database import get_conn
from core.feishu_bot import send_text_message

logger = logging.getLogger(__name__)

# 所有需要监控的API接口
MONITORED_APIS = {
    # Tushare接口
    'tushare': [
        'rt_k', 'moneyflow', 'daily', 'index_daily', 'ths_daily',
        'daily_basic', 'limit_list_d', 'top_list', 'top_inst',
        'margin', 'moneyflow_hsgt', 'hk_hold', 'trade_cal'
    ],
    # RealtimeNews.AI接口
    'realtime_news': [
        'fetch_news', 'get_factor', 'get_factors_batch',
        'get_signals_summary', 'get_macro_snapshot'
    ],
    # 阿里百炼接口
    'aliyun_llm': [
        'qwen_max_chat', 'qwen_vl_chat', 'qwen_search'
    ],
    # Web服务
    'web': [
        'web_fetch', 'web_search'
    ]
}


@dataclass
class APICallRecord:
    """API调用记录"""
    id: Optional[int] = None
    ts: str = ''
    date: str = ''
    api_provider: str = ''   # tushare / realtime_news / aliyun_llm / web
    api_name: str = ''       # rt_k / get_factor / qwen_max_chat等
    params: str = ''         # 参数摘要
    status: str = ''         # success / error / timeout
    http_code: int = 0       # HTTP状态码
    response_size: int = 0
    duration_ms: int = 0
    error_msg: str = ''      # 错误信息
    source: str = ''         # heartbeat / user_query / batch_job / health_check
    notes: str = ''
    
    def __post_init__(self):
        if not self.ts:
            self.ts = datetime.now().isoformat()
        if not self.date:
            self.date = datetime.now().strftime('%Y-%m-%d')


def init_api_monitor_tables():
    """初始化API监控表"""
    with get_conn() as conn:
        # API调用详细记录表
        conn.execute("""
            CREATE TABLE IF NOT EXISTS api_call_records (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                ts              TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
                date            TEXT    NOT NULL,
                api_provider    TEXT    NOT NULL,       -- tushare / realtime_news / aliyun_llm / web
                api_name        TEXT    NOT NULL,       -- 具体接口名
                params          TEXT,                   -- 参数摘要(JSON)
                status          TEXT    DEFAULT 'success', -- success / error / timeout
                http_code       INTEGER DEFAULT 0,      -- HTTP状态码
                response_size   INTEGER DEFAULT 0,      -- 响应大小(字节)
                duration_ms     INTEGER DEFAULT 0,      -- 耗时(毫秒)
                error_msg       TEXT,                   -- 错误信息
                source          TEXT,                   -- 调用来源
                notes           TEXT
            )
        """)
        
        # 创建索引
        conn.execute("CREATE INDEX IF NOT EXISTS idx_api_date ON api_call_records(date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_api_provider_api ON api_call_records(api_provider, api_name, date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_api_status ON api_call_records(status, date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_api_ts ON api_call_records(ts)")
        
        # 接口健康状态表（实时统计）
        conn.execute("""
            CREATE TABLE IF NOT EXISTS api_health_status (
                api_provider    TEXT    NOT NULL,
                api_name        TEXT    NOT NULL,
                date            TEXT    NOT NULL,
                total_calls     INTEGER DEFAULT 0,
                success_calls   INTEGER DEFAULT 0,
                error_calls     INTEGER DEFAULT 0,
                timeout_calls   INTEGER DEFAULT 0,
                avg_duration_ms INTEGER DEFAULT 0,
                last_call_ts    TEXT,
                last_error_ts   TEXT,
                last_error_msg  TEXT,
                status          TEXT    DEFAULT 'healthy', -- healthy / warning / critical / down
                PRIMARY KEY (api_provider, api_name, date)
            )
        """)
        
        # 预警记录表
        conn.execute("""
            CREATE TABLE IF NOT EXISTS api_alert_log (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                ts              TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
                date            TEXT    NOT NULL,
                api_provider    TEXT    NOT NULL,
                api_name        TEXT    NOT NULL,
                alert_type      TEXT    NOT NULL,       -- error_rate / timeout / down / recovered
                severity        TEXT    NOT NULL,       -- warning / critical
                message         TEXT    NOT NULL,
                details         TEXT,                   -- JSON详情
                is_resolved     INTEGER DEFAULT 0,      -- 0=未解决 1=已解决
                resolved_ts     TEXT
            )
        """)
        
        # 创建索引
        conn.execute("CREATE INDEX IF NOT EXISTS idx_alert_date ON api_alert_log(date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_alert_unresolved ON api_alert_log(is_resolved)")
        
        conn.commit()
        logger.info("API监控表初始化完成")


def record_api_call(
    api_provider: str,
    api_name: str,
    params: Optional[Dict] = None,
    status: str = 'success',
    http_code: int = 0,
    response_size: int = 0,
    duration_ms: int = 0,
    error_msg: str = '',
    source: str = 'unknown',
    notes: str = ''
) -> int:
    """
    记录一次API调用
    
    所有API调用都必须经过此函数记录！
    """
    try:
        record = APICallRecord(
            api_provider=api_provider,
            api_name=api_name,
            params=json.dumps(params, ensure_ascii=False)[:500] if params else '',
            status=status,
            http_code=http_code,
            response_size=response_size,
            duration_ms=duration_ms,
            error_msg=error_msg[:500] if error_msg else '',
            source=source,
            notes=notes
        )
        
        with get_conn() as conn:
            cursor = conn.execute("""
                INSERT INTO api_call_records 
                (ts, date, api_provider, api_name, params, status, http_code,
                 response_size, duration_ms, error_msg, source, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                record.ts, record.date, record.api_provider, record.api_name,
                record.params, record.status, record.http_code,
                record.response_size, record.duration_ms, record.error_msg,
                record.source, record.notes
            ))
            conn.commit()
            
            # 更新健康状态
            _update_health_status(conn, api_provider, api_name, record.date, status, duration_ms, error_msg)
            
            return cursor.lastrowid
            
    except Exception as e:
        logger.error(f"记录API调用失败: {e}")
        return -1


def _update_health_status(conn, provider: str, api_name: str, date: str, 
                          status: str, duration_ms: int, error_msg: str):
    """更新接口健康状态"""
    try:
        # 获取今日统计
        cursor = conn.execute("""
            SELECT 
                COUNT(*) as total,
                SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) as success,
                SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) as errors,
                SUM(CASE WHEN status='timeout' THEN 1 ELSE 0 END) as timeouts,
                AVG(duration_ms) as avg_duration
            FROM api_call_records
            WHERE api_provider=? AND api_name=? AND date=?
        """, (provider, api_name, date))
        
        row = cursor.fetchone()
        total = row['total'] or 0
        success = row['success'] or 0
        errors = row['errors'] or 0
        timeouts = row['timeouts'] or 0
        avg_duration = int(row['avg_duration'] or 0)
        
        # 计算状态
        error_rate = errors / total if total > 0 else 0
        if error_rate >= 0.5 or status == 'down':
            health_status = 'critical'
        elif error_rate >= 0.2 or status == 'timeout':
            health_status = 'warning'
        else:
            health_status = 'healthy'
        
        # 更新或插入
        conn.execute("""
            INSERT INTO api_health_status 
            (api_provider, api_name, date, total_calls, success_calls, error_calls, 
             timeout_calls, avg_duration_ms, last_call_ts, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now','localtime'), ?)
            ON CONFLICT(api_provider, api_name, date) DO UPDATE SET
                total_calls=excluded.total_calls,
                success_calls=excluded.success_calls,
                error_calls=excluded.error_calls,
                timeout_calls=excluded.timeout_calls,
                avg_duration_ms=excluded.avg_duration_ms,
                last_call_ts=excluded.last_call_ts,
                status=excluded.status
        """, (provider, api_name, date, total, success, errors, timeouts, avg_duration, health_status))
        
        # 如果有错误，记录最后错误信息
        if status in ('error', 'timeout'):
            conn.execute("""
                UPDATE api_health_status
                SET last_error_ts = datetime('now','localtime'),
                    last_error_msg = ?
                WHERE api_provider=? AND api_name=? AND date=?
            """, (error_msg[:200], provider, api_name, date))
        
        conn.commit()
        
    except Exception as e:
        logger.error(f"更新健康状态失败: {e}")


def check_api_health() -> List[Dict]:
    """
    检查所有接口健康状态，返回需要预警的接口
    
    Returns:
        需要预警的接口列表
    """
    alerts = []
    today = datetime.now().strftime('%Y-%m-%d')
    
    with get_conn() as conn:
        # 检查今日所有接口状态
        cursor = conn.execute("""
            SELECT api_provider, api_name, total_calls, success_calls, error_calls,
                   timeout_calls, avg_duration_ms, last_error_ts, last_error_msg, status
            FROM api_health_status
            WHERE date=? AND status IN ('warning', 'critical', 'down')
            ORDER BY error_calls DESC
        """, (today,))
        
        for row in cursor.fetchall():
            total = row['total_calls']
            errors = row['error_calls']
            error_rate = errors / total if total > 0 else 0
            
            alert = {
                'api_provider': row['api_provider'],
                'api_name': row['api_name'],
                'status': row['status'],
                'total_calls': total,
                'error_calls': errors,
                'error_rate': f"{error_rate*100:.1f}%",
                'avg_duration_ms': row['avg_duration_ms'],
                'last_error': row['last_error_msg'][:100] if row['last_error_msg'] else None
            }
            alerts.append(alert)
    
    return alerts


def send_api_alert(alerts: List[Dict]):
    """发送API异常预警到飞书"""
    if not alerts:
        return
    
    messages = []
    for alert in alerts:
        severity = "🚨" if alert['status'] == 'critical' else "⚠️"
        msg = f"""
{severity} API接口异常: {alert['api_provider']}.{alert['api_name']}
━━━━━━━━━━━━━━━━━━━━━
状态: {alert['status'].upper()}
今日调用: {alert['total_calls']}次
失败次数: {alert['error_calls']}次
失败率: {alert['error_rate']}
平均耗时: {alert['avg_duration_ms']}ms
"""
        if alert['last_error']:
            msg += f"最后错误: {alert['last_error']}\n"
        
        messages.append(msg)
    
    # 合并发送到招财进宝群
    full_message = "📊 API健康预警\n" + "="*40 + "\n\n" + "\n\n".join(messages)
    send_text_message(full_message, group='caizhaojinbao')
    logger.info(f"已发送API异常预警到招财进宝群，共{len(alerts)}个接口")


def get_api_call_summary(days: int = 7) -> Dict:
    """获取API调用汇总报告"""
    start_date = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
    
    with get_conn() as conn:
        # 按接口统计
        cursor = conn.execute("""
            SELECT 
                api_provider,
                api_name,
                COUNT(*) as total_calls,
                SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) as success,
                SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) as errors,
                SUM(CASE WHEN status='timeout' THEN 1 ELSE 0 END) as timeouts,
                AVG(duration_ms) as avg_duration
            FROM api_call_records
            WHERE date >= ?
            GROUP BY api_provider, api_name
            ORDER BY total_calls DESC
        """, (start_date,))
        
        summary = []
        for row in cursor.fetchall():
            total = row['total_calls']
            success_rate = row['success'] / total * 100 if total > 0 else 0
            summary.append({
                'provider': row['api_provider'],
                'api': row['api_name'],
                'calls': total,
                'success': row['success'],
                'errors': row['errors'],
                'timeouts': row['timeouts'],
                'success_rate': f"{success_rate:.1f}%",
                'avg_duration': f"{row['avg_duration']:.0f}ms"
            })
        
        return {
            'period': f"{start_date} 至今天",
            'total_apis': len(summary),
            'apis': summary
        }


# ============ 装饰器：自动记录API调用 ============

def track_api_call(api_provider: str, api_name: str, source: str = 'unknown'):
    """
    装饰器：自动记录API调用
    
    用法:
        @track_api_call('tushare', 'rt_k', source='heartbeat')
        def fetch_rt_k(code):
            ...
    """
    def decorator(func):
        def wrapper(*args, **kwargs):
            start_time = datetime.now()
            status = 'success'
            http_code = 200
            response_size = 0
            error_msg = ''
            
            try:
                result = func(*args, **kwargs)
                # 估算响应大小
                if result is not None:
                    try:
                        response_size = len(str(result))
                    except:
                        pass
                return result
                
            except Exception as e:
                status = 'error'
                error_msg = str(e)
                http_code = getattr(e, 'code', 500)
                raise
                
            finally:
                duration = int((datetime.now() - start_time).total_seconds() * 1000)
                
                # 提取参数摘要
                params_summary = {}
                if args:
                    params_summary['args'] = str(args)[:100]
                if kwargs:
                    params_summary['kwargs'] = {k: str(v)[:50] for k, v in kwargs.items()}
                
                record_api_call(
                    api_provider=api_provider,
                    api_name=api_name,
                    params=params_summary,
                    status=status,
                    http_code=http_code,
                    response_size=response_size,
                    duration_ms=duration,
                    error_msg=error_msg,
                    source=source
                )
        
        return wrapper
    return decorator


# ============ 心跳任务 ============

def task_api_health_check():
    """
    API健康检查任务
    运行时机: 每次心跳时调用
    """
    try:
        # 检查健康状态
        alerts = check_api_health()
        
        if alerts:
            # 发送预警
            send_api_alert(alerts)
            return {'success': True, 'alerts': len(alerts), 'alerted': True}
        else:
            logger.info("所有API接口健康")
            return {'success': True, 'alerts': 0, 'alerted': False}
            
    except Exception as e:
        logger.error(f"API健康检查失败: {e}")
        return {'success': False, 'error': str(e)}


# ============ 初始化 ============

if __name__ == '__main__':
    # 初始化表
    init_api_monitor_tables()
    print("API监控表初始化完成")
    
    # 测试记录
    record_api_call('tushare', 'rt_k', {'code': '000001.SZ'}, 'success', 200, 1024, 150, source='test')
    print("测试记录已写入")
    
    # 检查健康状态
    alerts = check_api_health()
    print(f"异常接口: {len(alerts)}")
