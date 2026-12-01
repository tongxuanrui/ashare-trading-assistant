"""
数据库子模块 - cache
从 core/db/analysis.py 拆分而来
"""

import logging
logger = logging.getLogger("core.db.cache")

from core.db.connection import get_conn, _get_conn

from datetime import datetime, timedelta

def add_daily_review(date_str, market_summary=None, sentiment_score=None,
                     index_sh_change=None, index_sz_change=None, index_cy_change=None,
                     holdings_review=None, pnl_total=None,
                     decisions_json=None, accuracy=None,
                     lessons=None, improvements=None):
    """添加每日复盘"""
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO daily_review "
            "(date, market_summary, sentiment_score, index_sh_change, index_sz_change, index_cy_change, "
            "holdings_review, pnl_total, decisions_json, accuracy, lessons, improvements) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (date_str, market_summary, sentiment_score, index_sh_change, index_sz_change, index_cy_change,
             holdings_review, pnl_total, decisions_json, accuracy, lessons, improvements)
        )

def get_daily_review(date_str):
    """获取某日复盘"""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM daily_review WHERE date=?", (date_str,)
        ).fetchone()
        return dict(row) if row else None

def cache_daily_bars(ts_code: str, df):
    """缓存日线数据"""
    if df is None or df.empty:
        return
    with get_conn() as conn:
        for _, row in df.iterrows():
            try:
                conn.execute(
                    """INSERT OR REPLACE INTO cache_daily 
                       (code, trade_date, open, high, low, close, vol, amount)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (ts_code, str(row.get('trade_date', '')),
                     float(row.get('open', 0)), float(row.get('high', 0)),
                     float(row.get('low', 0)), float(row.get('close', 0)),
                     float(row.get('vol', 0)), float(row.get('amount', 0)))
                )
            except Exception as e:
                import logging; logging.warning(f"cache write failed: {e}")

def cache_moneyflow_rows(ts_code: str, df):
    """缓存资金流向数据"""
    if df is None or df.empty:
        return
    with get_conn() as conn:
        for _, row in df.iterrows():
            try:
                conn.execute(
                    """INSERT OR REPLACE INTO cache_moneyflow 
                       (code, trade_date, buy_sm_vol, buy_sm_amount, sell_sm_vol, sell_sm_amount,
                        buy_md_vol, buy_md_amount, sell_md_vol, sell_md_amount,
                        buy_lg_vol, buy_lg_amount, sell_lg_vol, sell_lg_amount,
                        buy_elg_vol, buy_elg_amount, sell_elg_vol, sell_elg_amount,
                        net_mf_vol, net_mf_amount)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (ts_code, str(row.get('trade_date', '')),
                     float(row.get('buy_sm_vol', 0)), float(row.get('buy_sm_amount', 0)),
                     float(row.get('sell_sm_vol', 0)), float(row.get('sell_sm_amount', 0)),
                     float(row.get('buy_md_vol', 0)), float(row.get('buy_md_amount', 0)),
                     float(row.get('sell_md_vol', 0)), float(row.get('sell_md_amount', 0)),
                     float(row.get('buy_lg_vol', 0)), float(row.get('buy_lg_amount', 0)),
                     float(row.get('sell_lg_vol', 0)), float(row.get('sell_lg_amount', 0)),
                     float(row.get('buy_elg_vol', 0)), float(row.get('buy_elg_amount', 0)),
                     float(row.get('sell_elg_vol', 0)), float(row.get('sell_elg_amount', 0)),
                     float(row.get('net_mf_vol', 0)), float(row.get('net_mf_amount', 0)))
                )
            except Exception as e:
                import logging; logging.warning(f"cache write failed: {e}")

def get_cached_moneyflow(ts_code: str, start_date: str, end_date: str) -> list:
    """获取缓存的资金流向数据"""
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT * FROM cache_moneyflow 
               WHERE code=? AND trade_date BETWEEN ? AND ?
               ORDER BY trade_date""",
            (ts_code, start_date, end_date)
        ).fetchall()
        return [dict(r) for r in rows]

def get_cache_last_date(ts_code: str, table: str = 'cache_daily') -> str:
    """获取某股票缓存的最新日期
    
    Args:
        ts_code: 股票代码
        table: 表名 (cache_daily 或 cache_moneyflow)
    
    Returns:
        最新日期字符串 YYYYMMDD，无缓存返回 None
    """
    with get_conn() as conn:
        if table == 'cache_daily':
            row = conn.execute(
                "SELECT MAX(trade_date) FROM cache_daily WHERE code=?",
                (ts_code,)
            ).fetchone()
        elif table == 'cache_moneyflow':
            row = conn.execute(
                "SELECT MAX(trade_date) FROM cache_moneyflow WHERE code=?",
                (ts_code,)
            ).fetchone()
        else:
            return None
        return row[0] if row and row[0] else None

def save_daily_to_cache(code: str, df_data):
    """保存日线数据到缓存
    
    Args:
        code: 股票代码
        df_data: DataFrame，包含日线数据
    """
    if df_data is None or df_data.empty:
        return
    
    with get_conn() as conn:
        for _, row in df_data.iterrows():
            try:
                conn.execute(
                    """INSERT OR REPLACE INTO cache_daily 
                       (code, trade_date, open, high, low, close, pre_close, 
                        change, pct_chg, vol, amount)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (code, str(row.get('trade_date', '')),
                     float(row.get('open', 0)), float(row.get('high', 0)),
                     float(row.get('low', 0)), float(row.get('close', 0)),
                     float(row.get('pre_close', 0)), float(row.get('change', 0)),
                     float(row.get('pct_chg', 0)), float(row.get('vol', 0)),
                     float(row.get('amount', 0)))
                )
            except Exception as e:
                import logging; logging.warning(f"cache write failed: {e}")

def get_cached_daily(code: str, start_date: str = None, end_date: str = None, limit: int = None) -> list:
    """从缓存获取日线数据
    
    Args:
        code: 股票代码
        start_date: 开始日期 YYYYMMDD
        end_date: 结束日期 YYYYMMDD
        limit: 限制返回条数
    
    Returns:
        list[dict] 日线数据列表
    """
    with get_conn() as conn:
        sql = "SELECT * FROM cache_daily WHERE code=?"
        params = [code]
        
        if start_date:
            sql += " AND trade_date >= ?"
            params.append(start_date)
        if end_date:
            sql += " AND trade_date <= ?"
            params.append(end_date)
        
        sql += " ORDER BY trade_date DESC"
        
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

def get_cached_daily_df(code: str, start_date: str = None, end_date: str = None, limit: int = None):
    """从缓存获取日线数据（返回DataFrame）
    
    Returns:
        pd.DataFrame
    """
    import pandas as pd
    data = get_cached_daily(code, start_date, end_date, limit)
    if not data:
        return pd.DataFrame()
    return pd.DataFrame(data)

def get_daily_smart(ts_code: str, start_date: str = None, end_date: str = None, 
                    limit: int = None, use_cache: bool = True) -> 'pd.DataFrame':
    """智能获取日线数据（优先从缓存读取，缺失部分调用API）
    
    这是获取日线数据的推荐入口：
    1. 先检查本地缓存
    2. 如果缓存完整，直接返回
    3. 如果缓存缺失，调用Tushare API补充
    4. 将API返回的数据存入缓存
    5. 返回完整数据
    
    Args:
        ts_code: 股票代码 (如 '002261.SZ')
        start_date: 开始日期 YYYYMMDD，默认60天前
        end_date: 结束日期 YYYYMMDD，默认今天
        limit: 限制返回条数（优先于日期范围）
        use_cache: 是否使用缓存（默认True）
    
    Returns:
        pd.DataFrame: 日线数据，包含列：
            trade_date, open, high, low, close, pre_close, 
            change, pct_chg, vol, amount
    """
    import pandas as pd
    from datetime import datetime, timedelta
    from core.tushare_client import get_daily as get_daily_from_api
    
    # 设置默认日期范围
    if end_date is None:
        end_date = datetime.now().strftime('%Y%m%d')
    if start_date is None:
        if limit:
            # 如果指定了limit，多取一些数据确保有足够缓存
            start_date = (datetime.now() - timedelta(days=limit + 30)).strftime('%Y%m%d')
        else:
            start_date = (datetime.now() - timedelta(days=60)).strftime('%Y%m%d')
    
    # 如果不使用缓存，直接调用API
    if not use_cache:
        return get_daily_from_api(ts_code=ts_code, start_date=start_date, end_date=end_date)
    
    # 1. 先尝试从缓存获取
    cached_data = get_cached_daily(ts_code, start_date, end_date, limit)
    
    if cached_data:
        # 检查缓存是否完整（覆盖整个日期范围）
        cached_dates = set(d['trade_date'] for d in cached_data)
        
        # 生成期望的日期列表（交易日）
        # 简化处理：假设每天都有数据，实际应该排除周末节假日
        start_dt = datetime.strptime(start_date, '%Y%m%d')
        end_dt = datetime.strptime(end_date, '%Y%m%d')
        expected_dates = set()
        current = start_dt
        while current <= end_dt:
            expected_dates.add(current.strftime('%Y%m%d'))
            current += timedelta(days=1)
        
        # 如果缓存完整，直接返回
        if cached_dates.issuperset(expected_dates) or len(cached_data) >= len(expected_dates) * 0.8:
            df = pd.DataFrame(cached_data)
            if limit:
                df = df.head(limit)
            return df
    
    # 2. 缓存不完整，调用API获取
    df_api = get_daily_from_api(ts_code=ts_code, start_date=start_date, end_date=end_date)
    
    if df_api is not None and not df_api.empty:
        # 3. 保存到缓存
        save_daily_to_cache(ts_code, df_api)
        
        if limit:
            df_api = df_api.head(limit)
        return df_api
    
    # 4. API也失败了，返回缓存的数据（即使不完整）
    if cached_data:
        df = pd.DataFrame(cached_data)
        if limit:
            df = df.head(limit)
        return df
    
    return pd.DataFrame()
