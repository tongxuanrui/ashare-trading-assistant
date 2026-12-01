"""
数据库子模块 - watchlist
从 core/database.py 拆分而来
"""

import logging

logger = logging.getLogger("core.db.watchlist")

from core.db.connection import get_conn, _get_conn
from core.l2_pg import connection, fetchall_dict
from core.business_store import snapshot_watchlist


def get_watchlist(category=None, is_active=1):
    """获取监控股票池"""
    sql = "SELECT * FROM watchlist WHERE is_active=%s "
    params = [bool(is_active)]
    if category:
        sql += "AND pool_type=%s "
        params.append(category)
    return fetchall_dict(sql + "ORDER BY code", tuple(params))

def add_watchlist(code, ts_code, name, market, category='monitor', notes=None):
    """添加监控股票"""
    add_to_watchlist(code, name, category)

def remove_watchlist(code):
    """移除监控股票"""
    remove_from_watchlist(code)

def get_watchlist_codes() -> list:
    """获取监控股票代码列表"""
    return [
        row["code"] for row in fetchall_dict(
            "SELECT code FROM watchlist WHERE is_active=true ORDER BY code"
        )
    ]

def add_to_watchlist(code: str, name: str = None, pool_type: str = 'monitor', reason: str = None):
    """添加股票到监控池"""
    with connection() as conn:
        with conn.cursor() as cur:
            snapshot_watchlist(cur, f"before add/reactivate {code}")
            cur.execute(
                """
                INSERT INTO watchlist(
                    code,name,pool_type,added_date,is_active
                )
                VALUES(%s,%s,%s,CURRENT_DATE,true)
                ON CONFLICT(code) DO UPDATE SET
                  name=COALESCE(excluded.name,watchlist.name),
                  pool_type=excluded.pool_type,
                  is_active=true
                """,
                (code, name, pool_type),
            )

def remove_from_watchlist(code: str):
    """从监控池移除股票"""
    with connection() as conn:
        with conn.cursor() as cur:
            snapshot_watchlist(cur, f"before deactivate {code}")
            cur.execute(
                "UPDATE watchlist SET is_active=false WHERE code=%s",
                (code,),
            )

def refresh_watchlist_daily_cache(watchlist_codes: list = None):
    """刷新股票池日线缓存
    
    获取股票池所有股票的日线数据，补充缺失的历史数据
    
    Args:
        watchlist_codes: 股票代码列表，None则从数据库获取
    
    Returns:
        dict: {'updated': int, 'errors': list}
    """
    from datetime import datetime, timedelta
    
    if watchlist_codes is None:
        # 从数据库获取监控池
        watchlist_codes = get_watchlist_codes()
    
    if not watchlist_codes:
        return {'updated': 0, 'errors': []}
    
    # 计算需要获取的日期范围
    end_date = datetime.now().strftime('%Y%m%d')
    start_date = (datetime.now() - timedelta(days=120)).strftime('%Y%m%d')  # 4个月数据
    
    updated = 0
    errors = []
    
    for code in watchlist_codes:
        try:
            # 检查缓存的最新日期
            last_cached = get_cache_last_date(code, 'cache_daily')
            
            if last_cached and last_cached >= end_date:
                # 数据已是最新，跳过
                continue
            
            # 确定需要获取的起始日期
            fetch_start = start_date
            if last_cached:
                # 已有缓存，从上次缓存的第二天开始
                from datetime import datetime as dt
                last_dt = dt.strptime(last_cached, '%Y%m%d')
                fetch_start = (last_dt + timedelta(days=1)).strftime('%Y%m%d')
            
            if fetch_start > end_date:
                continue
            
            # 从API获取数据
            from core.tushare_client import get_daily
            df = get_daily(ts_code=code, start_date=fetch_start, end_date=end_date)
            
            if df is not None and not df.empty:
                save_daily_to_cache(code, df)
                updated += 1
                
        except Exception as e:
            errors.append({'code': code, 'error': str(e)})
    
    return {'updated': updated, 'errors': errors}

def batch_update_watchlist_cache(watchlist_codes: list = None, days: int = 60):
    """批量更新股票池日线缓存
    
    建议在每日收盘后运行，预加载所有监控股票的日线数据
    
    Args:
        watchlist_codes: 股票代码列表，None则从数据库获取监控池
        days: 获取多少天的历史数据
    
    Returns:
        dict: {'success': int, 'failed': int, 'details': list}
    """
    from datetime import datetime, timedelta
    
    if watchlist_codes is None:
        watchlist_codes = get_watchlist_codes()
    
    if not watchlist_codes:
        return {'success': 0, 'failed': 0, 'details': []}
    
    end_date = datetime.now().strftime('%Y%m%d')
    start_date = (datetime.now() - timedelta(days=days)).strftime('%Y%m%d')
    
    success = 0
    failed = 0
    details = []
    
    for code in watchlist_codes:
        try:
            # 使用智能获取（会自动缓存）
            df = get_daily_smart(ts_code=code, start_date=start_date, end_date=end_date)
            
            if df is not None and not df.empty:
                success += 1
                details.append({'code': code, 'status': 'success', 'rows': len(df)})
            else:
                failed += 1
                details.append({'code': code, 'status': 'empty', 'rows': 0})
                
        except Exception as e:
            failed += 1
            details.append({'code': code, 'status': 'error', 'error': str(e)})
    
    return {'success': success, 'failed': failed, 'details': details}
