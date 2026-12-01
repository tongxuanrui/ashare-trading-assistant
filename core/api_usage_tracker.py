# -*- coding: utf-8 -*-
"""
API调用记录和费用监控模块

记录所有API调用，估算费用，生成每日报告
"""

import sys
sys.path.insert(0, '.')

import os
import json
import logging
from datetime import datetime, timedelta
from functools import wraps
from typing import Dict, List, Optional, Callable
from dataclasses import dataclass, asdict

from core.database import get_conn

logger = logging.getLogger(__name__)

# API费用配置 (单位: 元或积分)
API_COST_CONFIG = {
    # Tushare接口 (积分)
    'tushare': {
        'rt_k': {'points': 50, 'type': 'points'},
        'moneyflow': {'points': 200, 'type': 'points'},
        'daily': {'points': 200, 'type': 'points'},
        'index_daily': {'points': 200, 'type': 'points'},
        'ths_daily': {'points': 200, 'type': 'points'},
        'daily_basic': {'points': 200, 'type': 'points'},
        'limit_list_d': {'points': 500, 'type': 'points'},
        'top_list': {'points': 500, 'type': 'points'},
        'top_inst': {'points': 500, 'type': 'points'},
        'margin': {'points': 300, 'type': 'points'},
        'moneyflow_hsgt': {'points': 200, 'type': 'points'},
        'hk_hold': {'points': 300, 'type': 'points'},
        'stock_basic': {'points': 100, 'type': 'points'},
        'trade_cal': {'points': 50, 'type': 'points'},
        'adj_factor': {'points': 200, 'type': 'points'},
        'default': {'points': 200, 'type': 'points'},
    },
    # 大模型接口 (人民币)
    'llm': {
        'kimi': {'cost': 0.05, 'type': 'money', 'unit': 'per_call'},
        'claude': {'cost': 0.08, 'type': 'money', 'unit': 'per_call'},
        'default': {'cost': 0.05, 'type': 'money', 'unit': 'per_call'},
    },
    # Web服务 (免费)
    'web': {
        'fetch': {'cost': 0, 'type': 'free'},
        'default': {'cost': 0, 'type': 'free'},
    }
}

# 积分兑换率 (6000积分 = 约100元/年)
POINTS_TO_MONEY_RATE = 100 / 6000  # 每积分约0.0167元


@dataclass
class APICallRecord:
    """API调用记录"""
    id: Optional[int] = None
    ts: str = ''
    date: str = ''
    api_type: str = ''  # tushare / llm / web
    api_name: str = ''  # rt_k / moneyflow / kimi等
    params: str = ''    # JSON格式参数摘要
    status: str = ''    # success / error
    response_size: int = 0
    duration_ms: int = 0
    cost_points: int = 0
    cost_money: float = 0.0
    source: str = ''    # heartbeat / user_query / batch_job
    notes: str = ''
    
    def __post_init__(self):
        if not self.ts:
            self.ts = datetime.now().isoformat()
        if not self.date:
            self.date = datetime.now().strftime('%Y-%m-%d')


def init_api_usage_tables():
    """初始化API调用记录表"""
    with get_conn() as conn:
        # API调用记录表
        conn.execute("""
            CREATE TABLE IF NOT EXISTS api_call_log (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ts          TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
                date        TEXT    NOT NULL,
                api_type    TEXT    NOT NULL,       -- tushare / llm / web
                api_name    TEXT    NOT NULL,       -- rt_k / moneyflow / kimi等
                params      TEXT,                   -- 参数摘要(JSON)
                status      TEXT    DEFAULT 'success',
                response_size INTEGER DEFAULT 0,
                duration_ms INTEGER DEFAULT 0,
                cost_points INTEGER DEFAULT 0,      -- 消耗积分
                cost_money  REAL    DEFAULT 0,      -- 消耗金额(元)
                source      TEXT,                   -- 调用来源
                notes       TEXT,
                INDEX idx_date (date),
                INDEX idx_api_type (api_type, date),
                INDEX idx_ts (ts)
            )
        """)
        
        # 每日费用汇总表
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_cost_summary (
                date            TEXT    PRIMARY KEY,
                tushare_calls   INTEGER DEFAULT 0,
                tushare_points  INTEGER DEFAULT 0,
                tushare_money   REAL    DEFAULT 0,
                llm_calls       INTEGER DEFAULT 0,
                llm_money       REAL    DEFAULT 0,
                web_calls       INTEGER DEFAULT 0,
                total_calls     INTEGER DEFAULT 0,
                total_money     REAL    DEFAULT 0,
                notes           TEXT
            )
        """)
        
        # 月度预算设置
        conn.execute("""
            CREATE TABLE IF NOT EXISTS budget_settings (
                id          INTEGER PRIMARY KEY,
                daily_limit REAL    DEFAULT 10.0,   -- 每日预算(元)
                monthly_limit REAL  DEFAULT 200.0,  -- 月度预算(元)
                alert_threshold REAL DEFAULT 0.8,   -- 告警阈值(80%)
                updated_at  TEXT    DEFAULT (datetime('now','localtime'))
            )
        """)
        
        # 初始化预算设置
        conn.execute("""
            INSERT OR IGNORE INTO budget_settings (id, daily_limit, monthly_limit)
            VALUES (1, 10.0, 200.0)
        """)
        
        conn.commit()
        logger.info("API usage tables initialized")


def record_api_call(
    api_type: str,
    api_name: str,
    params: Optional[Dict] = None,
    status: str = 'success',
    response_size: int = 0,
    duration_ms: int = 0,
    source: str = 'unknown',
    notes: str = ''
) -> int:
    """
    记录一次API调用
    
    Args:
        api_type: tushare / llm / web
        api_name: 具体接口名如 rt_k, moneyflow, kimi
        params: 调用参数摘要
        status: success / error
        response_size: 响应数据大小
        duration_ms: 调用耗时(毫秒)
        source: 调用来源 heartbeat / user_query / batch_job
        notes: 备注
    
    Returns:
        记录ID
    """
    # 计算费用
    cost_points = 0
    cost_money = 0.0
    
    if api_type in API_COST_CONFIG:
        config = API_COST_CONFIG[api_type].get(api_name, API_COST_CONFIG[api_type].get('default', {}))
        
        if config.get('type') == 'points':
            cost_points = config.get('points', 0)
            cost_money = cost_points * POINTS_TO_MONEY_RATE
        elif config.get('type') == 'money':
            cost_money = config.get('cost', 0)
    
    # 构建记录
    record = APICallRecord(
        api_type=api_type,
        api_name=api_name,
        params=json.dumps(params, ensure_ascii=False)[:500] if params else '',
        status=status,
        response_size=response_size,
        duration_ms=duration_ms,
        cost_points=cost_points,
        cost_money=cost_money,
        source=source,
        notes=notes
    )
    
    # 写入数据库
    with get_conn() as conn:
        cursor = conn.execute("""
            INSERT INTO api_call_log 
            (ts, date, api_type, api_name, params, status, response_size, 
             duration_ms, cost_points, cost_money, source, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            record.ts, record.date, record.api_type, record.api_name,
            record.params, record.status, record.response_size,
            record.duration_ms, record.cost_points, record.cost_money,
            record.source, record.notes
        ))
        conn.commit()
        return cursor.lastrowid


def log_tushare_call(api_name: str, **kwargs) -> int:
    """记录Tushare API调用"""
    return record_api_call(
        api_type='tushare',
        api_name=api_name,
        **kwargs
    )


def log_llm_call(model: str = 'default', **kwargs) -> int:
    """记录大模型调用"""
    return record_api_call(
        api_type='llm',
        api_name=model,
        **kwargs
    )


def log_web_call(service: str = 'fetch', **kwargs) -> int:
    """记录Web服务调用"""
    return record_api_call(
        api_type='web',
        api_name=service,
        **kwargs
    )


def get_daily_cost_summary(date: Optional[str] = None) -> Dict:
    """
    获取指定日期的费用汇总
    
    Args:
        date: 日期格式 YYYY-MM-DD，默认为今天
    
    Returns:
        费用汇总字典
    """
    if date is None:
        date = datetime.now().strftime('%Y-%m-%d')
    
    with get_conn() as conn:
        # 查询当日统计
        row = conn.execute("""
            SELECT 
                COUNT(*) as total_calls,
                SUM(CASE WHEN api_type='tushare' THEN 1 ELSE 0 END) as tushare_calls,
                SUM(CASE WHEN api_type='tushare' THEN cost_points ELSE 0 END) as tushare_points,
                SUM(CASE WHEN api_type='tushare' THEN cost_money ELSE 0 END) as tushare_money,
                SUM(CASE WHEN api_type='llm' THEN 1 ELSE 0 END) as llm_calls,
                SUM(CASE WHEN api_type='llm' THEN cost_money ELSE 0 END) as llm_money,
                SUM(CASE WHEN api_type='web' THEN 1 ELSE 0 END) as web_calls,
                SUM(cost_money) as total_money
            FROM api_call_log
            WHERE date = ?
        """, (date,)).fetchone()
        
        # 查询详细调用列表
        details = conn.execute("""
            SELECT api_type, api_name, COUNT(*) as count,
                   SUM(cost_points) as total_points,
                   SUM(cost_money) as total_money
            FROM api_call_log
            WHERE date = ?
            GROUP BY api_type, api_name
            ORDER BY total_money DESC
        """, (date,)).fetchall()
        
        return {
            'date': date,
            'total_calls': row[0] or 0,
            'tushare_calls': row[1] or 0,
            'tushare_points': row[2] or 0,
            'tushare_money': round(row[3] or 0, 4),
            'llm_calls': row[4] or 0,
            'llm_money': round(row[5] or 0, 4),
            'web_calls': row[6] or 0,
            'total_money': round(row[7] or 0, 4),
            'details': [dict(d) for d in details]
        }


def get_monthly_cost_summary(year_month: Optional[str] = None) -> Dict:
    """
    获取月度费用汇总
    
    Args:
        year_month: 格式 YYYY-MM，默认为本月
    """
    if year_month is None:
        year_month = datetime.now().strftime('%Y-%m')
    
    with get_conn() as conn:
        row = conn.execute("""
            SELECT 
                COUNT(*) as total_calls,
                SUM(cost_money) as total_money,
                SUM(cost_points) as total_points,
                COUNT(DISTINCT date) as active_days
            FROM api_call_log
            WHERE date LIKE ?
        """, (f'{year_month}%',)).fetchone()
        
        # 每日明细
        daily = conn.execute("""
            SELECT date,
                   COUNT(*) as calls,
                   SUM(cost_money) as money,
                   SUM(cost_points) as points
            FROM api_call_log
            WHERE date LIKE ?
            GROUP BY date
            ORDER BY date
        """, (f'{year_month}%',)).fetchall()
        
        return {
            'year_month': year_month,
            'total_calls': row[0] or 0,
            'total_money': round(row[1] or 0, 4),
            'total_points': row[2] or 0,
            'active_days': row[3] or 0,
            'avg_daily_cost': round((row[1] or 0) / max(row[3] or 1, 1), 4),
            'daily_breakdown': [dict(d) for d in daily]
        }


def generate_daily_report(date: Optional[str] = None) -> str:
    """
    生成每日费用报告
    
    Returns:
        格式化的报告文本
    """
    if date is None:
        date = datetime.now().strftime('%Y-%m-%d')
    
    summary = get_daily_cost_summary(date)
    budget = get_budget_settings()
    
    # 计算预算使用率
    daily_usage = summary['total_money'] / budget['daily_limit'] if budget['daily_limit'] > 0 else 0
    
    # 构建报告
    lines = [
        "=" * 50,
        f"📊 API费用日报 - {date}",
        "=" * 50,
        "",
        f"💰 总费用: ¥{summary['total_money']:.2f}",
        f"📞 总调用: {summary['total_calls']} 次",
        f"📊 预算使用: {daily_usage*100:.1f}% (限额 ¥{budget['daily_limit']})",
        "",
        "【费用明细】",
        f"  • Tushare: ¥{summary['tushare_money']:.2f} ({summary['tushare_calls']}次, {summary['tushare_points']}积分)",
        f"  • 大模型: ¥{summary['llm_money']:.2f} ({summary['llm_calls']}次)",
        f"  • Web服务: ¥{summary['web_calls'] * 0:.2f} ({summary['web_calls']}次, 免费)",
        "",
    ]
    
    # 添加详细调用列表
    if summary['details']:
        lines.append("【详细调用】")
        for item in summary['details'][:10]:  # 只显示前10
            lines.append(f"  • {item['api_type']}.{item['api_name']}: {item['count']}次 ¥{item['total_money']:.2f}")
        if len(summary['details']) > 10:
            lines.append(f"  ... 还有 {len(summary['details']) - 10} 项")
        lines.append("")
    
    # 告警提示
    if daily_usage >= budget['alert_threshold']:
        lines.append(f"⚠️ 警告: 今日费用已达预算的{daily_usage*100:.0f}%!")
    
    lines.append("=" * 50)
    
    return "\n".join(lines)


def get_budget_settings() -> Dict:
    """获取预算设置"""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM budget_settings WHERE id=1").fetchone()
        if row:
            return dict(row)
        return {'daily_limit': 10.0, 'monthly_limit': 200.0, 'alert_threshold': 0.8}


def update_budget_settings(daily_limit: Optional[float] = None,
                           monthly_limit: Optional[float] = None,
                           alert_threshold: Optional[float] = None):
    """更新预算设置"""
    with get_conn() as conn:
        updates = []
        params = []
        
        if daily_limit is not None:
            updates.append("daily_limit = ?")
            params.append(daily_limit)
        if monthly_limit is not None:
            updates.append("monthly_limit = ?")
            params.append(monthly_limit)
        if alert_threshold is not None:
            updates.append("alert_threshold = ?")
            params.append(alert_threshold)
        
        if updates:
            params.append(1)  # id
            conn.execute(f"""
                UPDATE budget_settings 
                SET {', '.join(updates)}, updated_at = datetime('now','localtime')
                WHERE id = ?
            """, params)
            conn.commit()


def check_budget_alert() -> Optional[str]:
    """
    检查预算告警
    
    Returns:
        如果有告警返回消息文本，否则返回None
    """
    today = datetime.now().strftime('%Y-%m-%d')
    summary = get_daily_cost_summary(today)
    budget = get_budget_settings()
    
    daily_usage = summary['total_money'] / budget['daily_limit'] if budget['daily_limit'] > 0 else 0
    
    if daily_usage >= 1.0:
        return f"🚨 预算超限! 今日费用¥{summary['total_money']:.2f} 已超过日限额¥{budget['daily_limit']}"
    elif daily_usage >= budget['alert_threshold']:
        return f"⚠️ 预算警告: 今日费用已达{daily_usage*100:.0f}% (¥{summary['total_money']:.2f}/¥{budget['daily_limit']})"
    
    return None


# 装饰器：自动记录API调用
def track_api_call(api_type: str, api_name: str, source: str = 'unknown'):
    """
    装饰器：自动记录函数调用
    
    用法:
        @track_api_call('tushare', 'rt_k', source='heartbeat')
        def fetch_rt_k(code):
            ...
    """
    def decorator(func: Callable):
        @wraps(func)
        def wrapper(*args, **kwargs):
            start_time = datetime.now()
            status = 'success'
            response_size = 0
            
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
                    api_type=api_type,
                    api_name=api_name,
                    params=params_summary,
                    status=status,
                    response_size=response_size,
                    duration_ms=duration,
                    source=source
                )
        
        return wrapper
    return decorator


# 初始化
if __name__ == '__main__':
    init_api_usage_tables()
    print("API usage tables initialized successfully")
