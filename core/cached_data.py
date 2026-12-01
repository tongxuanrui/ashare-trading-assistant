import sys


"""
带本地缓存的数据获取层 — 包装 tushare_client

核心原则：
  - 历史数据（T-1 及更早）→ 先查 SQLite 缓存，缺失才调 Tushare API，然后回写缓存
  - 当日数据（今天）→ 始终调实时接口，绝不缓存（盘中数据未定型）
  - 缓存只写入已收盘的完整日线，盘中不写

收益：
- 减少 80%+ 的 Tushare API 调用（历史数据只拉一次）
- 响应速度提升（本地 SQLite < 10ms vs API 300ms+）
- 避免因 API 限流导致数据拿不到
"""

import logging
from datetime import datetime, timedelta

import pandas as pd

from core.tushare_client import ts_call, get_daily as _api_get_daily, get_rt_k
from core.data_validator import is_trading_hours, is_after_close
from core.database import (
    ensure_db,
    get_cached_daily, cache_daily_bars, get_cache_last_date,
    get_cached_moneyflow, cache_moneyflow_rows,
)

logger = logging.getLogger(__name__)

# 确保数据库表存在
ensure_db()


def _yesterday_str():
    """昨天日期字符串"""
    return (datetime.now() - timedelta(days=1)).strftime('%Y%m%d')


def _today_str():
    return datetime.now().strftime('%Y%m%d')


def _is_today(date_str):
    """判断日期字符串是否为今天"""
    return date_str == _today_str()


def _safe_cache_end():
    """可安全缓存的截止日期 — 收盘后可以缓存当日，否则只缓存到昨天"""
    if is_after_close():
        return _today_str()
    return _yesterday_str()


def get_daily_cached(ts_code, start_date='', end_date='', force_api=False):
    """获取日线数据（历史走缓存，当日走实时接口）

    Args:
        ts_code: 股票代码
        start_date: 开始日期 YYYYMMDD
        end_date: 结束日期 YYYYMMDD（默认今天）
        force_api: 强制全部从API获取（忽略缓存）

    Returns:
        pd.DataFrame: 日线数据，按 trade_date 升序
    """
    today = _today_str()
    if not end_date:
        end_date = today
    if not start_date:
        start_date = (datetime.now() - timedelta(days=365)).strftime('%Y%m%d')

    # ── 情况1: force_api 强制全部走接口 ──
    if force_api:
        df = _api_get_daily(ts_code, start_date=start_date, end_date=end_date)
        # 只缓存已收盘的部分
        safe_end = _safe_cache_end()
        if not df.empty:
            history_part = df[df['trade_date'].astype(str) <= safe_end]
            if not history_part.empty:
                cache_daily_bars(ts_code, history_part)
        return df.sort_values('trade_date').reset_index(drop=True) if not df.empty else df

    # ── 情况2: 分拆为「历史段」+「当日段」 ──

    # 可安全缓存到哪天
    safe_end = _safe_cache_end()

    # 历史段：start_date ~ safe_end（走缓存）
    history_end = min(end_date, safe_end)
    history_df = _get_history_part(ts_code, start_date, history_end)

    # 当日段：如果 end_date 包含今天且还没收盘，走实时接口
    today_df = pd.DataFrame()
    if end_date >= today and not is_after_close():
        today_df = _get_today_part(ts_code, today)

    # 合并
    parts = [p for p in [history_df, today_df] if not p.empty]
    if not parts:
        return pd.DataFrame()

    result = pd.concat(parts, ignore_index=True)
    # 去重（以 trade_date 为准，优先保留实时数据）
    result = result.drop_duplicates(subset=['trade_date'], keep='last')
    return result.sort_values('trade_date').reset_index(drop=True)


def _get_history_part(ts_code, start_date, end_date):
    """历史数据段 — 先查缓存，缺失补API后回写"""
    if start_date > end_date:
        return pd.DataFrame()

    cached = get_cached_daily(ts_code, start_date, end_date)
    cache_last = get_cache_last_date(ts_code, 'daily')

    need_api = False
    api_start = start_date

    if cached.empty:
        need_api = True
    else:
        # 缓存最后日期比期望的早 → 需要补后面的
        if cache_last and cache_last < end_date:
            need_api = True
            try:
                api_start = (datetime.strptime(cache_last, '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
            except ValueError:
                api_start = start_date

        # 缓存最早日期比期望的晚 → 需要补前面的
        cached_earliest = str(cached.iloc[0].get('trade_date', ''))
        if cached_earliest > start_date:
            need_api = True
            api_start = start_date

    if need_api:
        api_df = _api_get_daily(ts_code, start_date=api_start, end_date=end_date)
        if not api_df.empty:
            inserted = cache_daily_bars(ts_code, api_df)
            logger.info(f'[cache] {ts_code} daily 补充 {inserted} 条 ({api_start}~{end_date})')
        cached = get_cached_daily(ts_code, start_date, end_date)

    return cached if not cached.empty else pd.DataFrame()


def _get_today_part(ts_code, today):
    """当日数据段 — 始终调实时接口，不缓存"""
    if is_trading_hours():
        # 盘中用 rt_k 实时行情
        rt = get_rt_k(ts_code)
        if not rt.empty:
            rt['trade_date'] = today
            return rt
        # rt_k 不可用时降级用 daily（但会警告数据可能滞后）
        logger.warning(f'[cache] {ts_code} rt_k 不可用，降级使用 daily（盘中数据可能滞后）')

    # 已收盘或 rt_k 不可用：用 daily 接口
    df = _api_get_daily(ts_code, trade_date=today)
    return df if not df.empty else pd.DataFrame()


def get_moneyflow_cached(ts_code, start_date='', end_date=''):
    """获取资金流向（历史走缓存，当日走实时接口）

    注意：资金流向数据只有收盘后才是完整的，盘中不缓存。
    """
    today = _today_str()
    if not end_date:
        end_date = today
    if not start_date:
        start_date = (datetime.now() - timedelta(days=120)).strftime('%Y%m%d')

    safe_end = _safe_cache_end()

    # ── 历史段：走缓存 ──
    history_end = min(end_date, safe_end)
    cached = pd.DataFrame()
    if start_date <= history_end:
        cached = get_cached_moneyflow(ts_code, start_date, history_end)
        cache_last = get_cache_last_date(ts_code, 'moneyflow')
        need_api = cached.empty or (cache_last and cache_last < history_end)

        if need_api:
            api_start = start_date
            if cache_last and cache_last >= start_date:
                try:
                    api_start = (datetime.strptime(cache_last, '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
                except ValueError:
                    pass

            api_df = ts_call('moneyflow', ts_code=ts_code, start_date=api_start, end_date=history_end)
            if not api_df.empty:
                inserted = cache_moneyflow_rows(ts_code, api_df)
                logger.info(f'[cache] {ts_code} moneyflow 补充 {inserted} 条')

            cached = get_cached_moneyflow(ts_code, start_date, history_end)

    # ── 当日段：走实时接口，不缓存 ──
    today_df = pd.DataFrame()
    if end_date >= today and not is_after_close():
        today_df = ts_call('moneyflow', ts_code=ts_code, trade_date=today)

    parts = [p for p in [cached, today_df] if not p.empty]
    if not parts:
        return pd.DataFrame()

    result = pd.concat(parts, ignore_index=True)
    result = result.drop_duplicates(subset=['trade_date'], keep='last')
    return result.sort_values('trade_date').reset_index(drop=True)

def warmup_cache(code_list, days=120):
    """预热缓存 — 批量下载指定股票的历史数据到本地

    建议在每日收盘后调用一次，后续分析就不需要再调 API。
    只缓存已收盘的完整日线，不缓存盘中未定型的数据。

    Args:
        code_list: 股票代码列表
        days: 缓存天数
    """
    safe_end = _safe_cache_end()
    start = (datetime.now() - timedelta(days=days)).strftime('%Y%m%d')

    total_daily = 0
    total_mf = 0

    for code in code_list:
        # 日线
        cache_last = get_cache_last_date(code, 'daily')
        if not cache_last or cache_last < safe_end:
            api_start = start
            if cache_last:
                try:
                    api_start = (datetime.strptime(cache_last, '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
                except ValueError:
                    pass
            df = _api_get_daily(code, start_date=api_start, end_date=safe_end)
            if not df.empty:
                n = cache_daily_bars(code, df)
                total_daily += n

        # 资金流向
        cache_last_mf = get_cache_last_date(code, 'moneyflow')
        if not cache_last_mf or cache_last_mf < safe_end:
            api_start = start
            if cache_last_mf:
                try:
                    api_start = (datetime.strptime(cache_last_mf, '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
                except ValueError:
                    pass
            mf = ts_call('moneyflow', ts_code=code, start_date=api_start, end_date=safe_end)
            if not mf.empty:
                n = cache_moneyflow_rows(code, mf)
                total_mf += n

    logger.info(f'[warmup] 预热完成: {len(code_list)}只股票, daily+{total_daily}条, moneyflow+{total_mf}条')
    return {'stocks': len(code_list), 'daily_rows': total_daily, 'moneyflow_rows': total_mf}
