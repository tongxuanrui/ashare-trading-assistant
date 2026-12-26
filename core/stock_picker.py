#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
监控池选股模块，含五项已实现筛选和五个预留结果字段
支持Level-2资金流向验证（可选增强）
"""

import logging
from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime, timedelta

import pandas as pd

logger = logging.getLogger(__name__)

# Level-2验证器（延迟导入，避免循环依赖）
_level2_validator = None

# ============ 模块级缓存 ============
_filtered_watchlist_cache = None
_filtered_watchlist_time = None
_FILTER_TTL = 60  # 监控池过滤结果缓存60秒

_rt_cache = {}
_rt_cache_time = {}
_RT_CACHE_TTL = 30  # 实时行情缓存30秒


def _get_l2_validator():
    """获取Level-2验证器（单例模式）"""
    global _level2_validator
    if _level2_validator is None:
        try:
            from services.level2 import Level2StockValidator
            _level2_validator = Level2StockValidator(
                inflow_threshold=500,      # 500万净流入阈值
                big_order_threshold=100,   # 100万大单阈值
                validation_window=30       # 30分钟统计窗口
            )
            logger.info("Level-2验证器初始化成功")
        except Exception as e:
            logger.warning(f"Level-2验证器初始化失败: {e}")
            _level2_validator = False  # 标记为不可用
    return _level2_validator if _level2_validator is not False else None


# ============ 工具函数 ============

def _to_ts_code(code: str) -> str:
    """将纯数字代码转为 Tushare ts_code 格式"""
    code = str(code).strip().upper()
    if '.' in code:
        return code
    if code.startswith(('0', '3')):
        return f"{code}.SZ"
    return f"{code}.SH"


def _pure_code(ts_code: str) -> str:
    """从 ts_code 提取纯数字代码"""
    return ts_code.split('.')[0]


def _is_excluded(ts_code: str, name: str = "") -> bool:
    """排除ST、科创板688、北交所8开头"""
    pure = _pure_code(ts_code)
    if pure.startswith('688'):
        return True
    if pure.startswith('8'):
        # 北交所8开头（按用户要求）
        return True
    if name and ('ST' in name or '退市' in name):
        return True
    return False


def _get_filtered_watchlist() -> List[Tuple[str, str]]:
    """
    获取过滤后的监控池代码列表（带缓存）

    Returns:
        [(ts_code, name), ...]
    """
    global _filtered_watchlist_cache, _filtered_watchlist_time

    now = datetime.now()
    if (_filtered_watchlist_cache is not None
            and _filtered_watchlist_time is not None
            and (now - _filtered_watchlist_time).total_seconds() < _FILTER_TTL):
        return _filtered_watchlist_cache

    from core.database import get_watchlist_codes

    try:
        codes = get_watchlist_codes()
    except Exception as e:
        logger.error(f"获取监控池失败: {e}")
        return []

    if not codes:
        return []

    # 尝试批量获取名称
    names = {}
    try:
        from core.tushare_client import get_stock_basic
        basic_df = get_stock_basic(fields='ts_code,name')
        if basic_df is not None and not basic_df.empty:
            for _, row in basic_df.iterrows():
                names[row['ts_code']] = str(row.get('name', ''))
    except Exception as e:
        logger.warning(f"获取股票基本信息失败: {e}")

    result = []
    for code in codes:
        ts_code = _to_ts_code(code)
        name = names.get(ts_code, "")
        if _is_excluded(ts_code, name):
            continue
        result.append((ts_code, name))

    _filtered_watchlist_cache = result
    _filtered_watchlist_time = now
    return result


def _get_daily_hist(ts_code: str, days: int = 30) -> pd.DataFrame:
    """
    获取历史日线数据（使用 ts_call 以兼容交易时段）

    Returns:
        按 trade_date 升序排列的 DataFrame
    """
    from core.tushare_client import ts_call

    end_date = datetime.now().strftime('%Y%m%d')
    start_date = (datetime.now() - timedelta(days=days + 15)).strftime('%Y%m%d')

    try:
        df = ts_call(
            'daily',
            ts_code=ts_code,
            start_date=start_date,
            end_date=end_date,
            fields='ts_code,trade_date,open,high,low,close,pre_close,pct_chg,vol,amount'
        )
        if df is None or df.empty:
            return pd.DataFrame()
        df['trade_date'] = pd.to_datetime(df['trade_date'])
        df = df.sort_values('trade_date').reset_index(drop=True)
        return df
    except Exception as e:
        logger.warning(f"获取历史日线失败 {ts_code}: {e}")
        return pd.DataFrame()


def _calc_ma(series: pd.Series, window: int) -> float:
    """计算最新移动平均值"""
    if len(series) < window:
        return float('nan')
    return float(series.iloc[-window:].mean())


def _calc_rsi(close: pd.Series, period: int = 14) -> float:
    """计算RSI指标"""
    if len(close) < period + 1:
        return float('nan')
    delta = close.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)

    avg_gain = float(gain.iloc[-period:].mean())
    avg_loss = float(loss.iloc[-period:].mean())

    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def _get_rt_data(ts_code: str) -> Optional[Dict[str, Any]]:
    """获取实时行情数据（带模块级缓存）"""
    global _rt_cache, _rt_cache_time

    now = datetime.now()
    if ts_code in _rt_cache and ts_code in _rt_cache_time:
        if (now - _rt_cache_time[ts_code]).total_seconds() < _RT_CACHE_TTL:
            return _rt_cache[ts_code]

    from core.tushare_client import get_rt_k
    try:
        df = get_rt_k(ts_code=ts_code)
        if df is None or df.empty:
            _rt_cache[ts_code] = None
            _rt_cache_time[ts_code] = now
            return None
        row = df.iloc[0].to_dict()
        _rt_cache[ts_code] = row
        _rt_cache_time[ts_code] = now
        return row
    except Exception as e:
        logger.warning(f"获取实时行情失败 {ts_code}: {e}")
        _rt_cache[ts_code] = None
        _rt_cache_time[ts_code] = now
        return None


# ============ 策略函数 ============

def strategy_breakout() -> List[str]:
    """
    放量突破策略
    监控池中今日涨幅>2%且成交量>5日均量1.5倍的股票
    """
    picks = []
    watchlist = _get_filtered_watchlist()

    for ts_code, _ in watchlist:
        try:
            rt = _get_rt_data(ts_code)
            if rt is None:
                continue

            pct_chg = rt.get('pct_chg')
            vol = rt.get('vol')
            if pct_chg is None or vol is None:
                continue

            pct_chg = float(pct_chg)
            vol = float(vol)

            if pct_chg <= 2:
                continue

            df = _get_daily_hist(ts_code, days=10)
            if df is None or df.empty or len(df) < 5:
                continue

            avg_vol_5 = float(df['vol'].iloc[-5:].mean())
            if avg_vol_5 <= 0:
                continue

            if vol > avg_vol_5 * 1.5:
                picks.append(_pure_code(ts_code))

        except Exception as e:
            logger.warning(f"放量突破计算失败 {ts_code}: {e}")
            continue

    return picks


def strategy_ma_bull() -> List[str]:
    """
    均线多头策略
    监控池中MA5>MA10>MA20的股票
    """
    picks = []
    watchlist = _get_filtered_watchlist()

    for ts_code, _ in watchlist:
        try:
            df = _get_daily_hist(ts_code, days=30)
            if df is None or df.empty or len(df) < 20:
                continue

            ma5 = _calc_ma(df['close'], 5)
            ma10 = _calc_ma(df['close'], 10)
            ma20 = _calc_ma(df['close'], 20)

            if pd.isna(ma5) or pd.isna(ma10) or pd.isna(ma20):
                continue

            if ma5 > ma10 > ma20:
                picks.append(_pure_code(ts_code))

        except Exception as e:
            logger.warning(f"均线多头计算失败 {ts_code}: {e}")
            continue

    return picks


def strategy_oversold() -> List[str]:
    """
    超跌反弹策略
    监控池中股价<MA20*0.95且RSI<40的股票
    """
    picks = []
    watchlist = _get_filtered_watchlist()

    for ts_code, _ in watchlist:
        try:
            df = _get_daily_hist(ts_code, days=35)
            if df is None or df.empty or len(df) < 20:
                continue

            close = float(df['close'].iloc[-1])
            ma20 = _calc_ma(df['close'], 20)
            rsi = _calc_rsi(df['close'], 14)

            if pd.isna(close) or pd.isna(ma20) or pd.isna(rsi):
                continue

            if close < ma20 * 0.95 and rsi < 40:
                picks.append(_pure_code(ts_code))

        except Exception as e:
            logger.warning(f"超跌反弹计算失败 {ts_code}: {e}")
            continue

    return picks


def strategy_sector_leader() -> List[str]:
    """
    板块龙头策略
    监控池中所属板块今日涨幅前3且个股涨幅>板块平均的股票
    """
    picks = []
    watchlist = _get_filtered_watchlist()
    if not watchlist:
        return []

    # 获取股票基本信息（行业）
    industries = {}
    try:
        from core.tushare_client import get_stock_basic
        basic_df = get_stock_basic(fields='ts_code,industry')
        if basic_df is not None and not basic_df.empty:
            for _, row in basic_df.iterrows():
                industries[row['ts_code']] = str(row.get('industry', '') or '')
    except Exception as e:
        logger.warning(f"获取行业信息失败: {e}")
        return []

    # 收集带行业的实时数据
    sector_data: Dict[str, List[float]] = {}   # {industry: [pct_chg, ...]}
    stock_data: List[Tuple[str, str, float]] = []  # [(ts_code, industry, pct_chg), ...]

    for ts_code, _ in watchlist:
        try:
            industry = industries.get(ts_code, '')
            if not industry:
                continue

            rt = _get_rt_data(ts_code)
            if rt is None:
                continue

            pct_chg = rt.get('pct_chg')
            if pct_chg is None:
                continue
            pct_chg = float(pct_chg)

            stock_data.append((ts_code, industry, pct_chg))
            sector_data.setdefault(industry, []).append(pct_chg)

        except Exception as e:
            logger.warning(f"板块龙头实时数据获取失败 {ts_code}: {e}")
            continue

    if not sector_data:
        return []

    # 计算各行业平均涨幅并取前3
    sector_avg = {
        industry: sum(chgs) / len(chgs)
        for industry, chgs in sector_data.items()
        if len(chgs) >= 1
    }

    if not sector_avg:
        return []

    top3_sectors = sorted(sector_avg.items(), key=lambda x: x[1], reverse=True)[:3]
    top3_names = {s[0] for s in top3_sectors}

    for ts_code, industry, pct_chg in stock_data:
        if industry in top3_names and pct_chg > sector_avg.get(industry, 0):
            picks.append(_pure_code(ts_code))

    return picks


def strategy_main_accumulation() -> List[str]:
    """
    主力吸筹策略
    监控池中近3日主力净流入>1000万且涨幅<5%的股票
    """
    picks = []
    watchlist = _get_filtered_watchlist()

    for ts_code, _ in watchlist:
        try:
            from core.tushare_client import ts_call

            end_date = datetime.now().strftime('%Y%m%d')
            start_date = (datetime.now() - timedelta(days=10)).strftime('%Y%m%d')

            mf_df = ts_call(
                'moneyflow',
                ts_code=ts_code,
                start_date=start_date,
                end_date=end_date
            )
            if mf_df is None or mf_df.empty:
                continue

            mf_df['trade_date'] = pd.to_datetime(mf_df['trade_date'])
            mf_df = mf_df.sort_values('trade_date').reset_index(drop=True)

            if len(mf_df) < 3:
                continue

            recent3 = mf_df.iloc[-3:]

            # 计算主力净流入 = 特大单净流入 + 大单净流入（单位：万元）
            main_net = 0.0
            if 'net_mf_amount' in recent3.columns:
                main_net = float(recent3['net_mf_amount'].sum())
            else:
                continue

            if main_net <= 1000:  # 1000万元
                continue

            # 获取近3日总涨幅
            df = _get_daily_hist(ts_code, days=10)
            if df is None or df.empty or len(df) < 3:
                continue

            total_pct_chg = float(df['pct_chg'].iloc[-3:].sum())

            if total_pct_chg < 5:
                picks.append(_pure_code(ts_code))

        except Exception as e:
            logger.warning(f"主力吸筹计算失败 {ts_code}: {e}")
            continue

    return picks


# ============ 选股执行入口 ============

def run_stock_picking() -> Dict[str, List[str]]:
    """
    执行五项选股规则，保留另外五个空字段以兼容原有结果格式。

    Returns:
        {策略名: [股票代码列表]}
    """
    logger.info("开始执行选股...")

    results = {}

    # 策略1: 放量突破
    try:
        results['放量突破'] = strategy_breakout()
    except Exception as e:
        logger.error(f"放量突破策略失败: {e}")
        results['放量突破'] = []

    # 策略2: 均线多头
    try:
        results['均线多头'] = strategy_ma_bull()
    except Exception as e:
        logger.error(f"均线多头策略失败: {e}")
        results['均线多头'] = []

    # 策略3: 超跌反弹
    try:
        results['超跌反弹'] = strategy_oversold()
    except Exception as e:
        logger.error(f"超跌反弹策略失败: {e}")
        results['超跌反弹'] = []

    # 策略4: 板块龙头
    try:
        results['板块龙头'] = strategy_sector_leader()
    except Exception as e:
        logger.error(f"板块龙头策略失败: {e}")
        results['板块龙头'] = []

    # 策略5: 主力吸筹
    try:
        results['主力吸筹'] = strategy_main_accumulation()
    except Exception as e:
        logger.error(f"主力吸筹策略失败: {e}")
        results['主力吸筹'] = []

    # 策略6-10: 暂时返回空列表，待实现
    results['北向青睐'] = []   # TODO: 待实现 — 基于北向资金持仓变化
    results['融资加仓'] = []   # TODO: 待实现 — 基于融资融券余额变化
    results['板块共振'] = []   # TODO: 待实现 — 基于多板块联动强度
    results['连板扩散'] = []   # TODO: 待实现 — 基于涨停板扩散效应
    results['同板块优选'] = []  # TODO: 待实现 — 基于板块内多因子排序

    logger.info("监控池选股结束，返回 %d 个结果字段（含 5 个预留字段）", len(results))
    return results


def format_picks_for_display(results: Dict[str, List[str]]) -> str:
    """
    格式化选股结果用于显示
    """
    lines = []
    lines.append(f"📊 {datetime.now().strftime('%Y-%m-%d')} 选股结果")
    lines.append("━" * 30)

    for strategy, stocks in results.items():
        if stocks:
            lines.append(f"\n【{strategy}】")
            for code in stocks:
                lines.append(f"  • {code}")

    return "\n".join(lines)


def run_stock_picking_with_l2() -> Dict[str, List[Tuple[str, Any]]]:
    """
    执行选股并添加Level-2资金流向验证（增强版）

    Returns:
        {策略名: [(股票代码, Level-2验证结果), ...]}
    """
    # 1. 执行原有选股
    picks = run_stock_picking()

    # 2. 获取Level-2验证器
    validator = _get_l2_validator()

    if validator is None:
        logger.warning("Level-2验证器不可用，返回原始选股结果")
        # 返回原始格式，验证结果为空
        return {k: [(code, None) for code in v] for k, v in picks.items()}

    # 3. 添加Level-2验证
    enhanced = {}
    for strategy, codes in picks.items():
        enhanced[strategy] = []
        for code in codes:
            try:
                result = validator.validate_stock(code)
                enhanced[strategy].append((code, result))
            except Exception as e:
                logger.error(f"Level-2验证失败 {code}: {e}")
                enhanced[strategy].append((code, None))

    logger.info("选股完成（含Level-2验证）")
    return enhanced


def format_l2_enhanced_picks(enhanced_results: Dict[str, List[Tuple[str, Any]]]) -> str:
    """
    格式化带Level-2验证的选股结果
    """
    lines = []
    lines.append(f"📊 {datetime.now().strftime('%Y-%m-%d')} Level-2增强选股结果")
    lines.append("━" * 50)

    for strategy, stocks in enhanced_results.items():
        if stocks:
            lines.append(f"\n【{strategy}】")
            for code, l2_result in stocks:
                if l2_result:
                    emoji_map = {
                        '强烈建议': '🔥',
                        '建议买入': '✅',
                        '中性观望': '➡️',
                        '谨慎观望': '⚠️',
                        '建议回避': '❌'
                    }
                    emoji = emoji_map.get(l2_result.status.value, '')
                    direction = "+" if l2_result.net_inflow > 0 else ""
                    lines.append(f"  {emoji} {code} [{l2_result.status.value}] "
                               f"资金{direction}{l2_result.net_inflow:.0f}万")
                else:
                    lines.append(f"  • {code} [Level-2未验证]")

    return "\n".join(lines)


def filter_picks_by_l2(enhanced_results: Dict[str, List[Tuple[str, Any]]],
                       min_status: str = '中性观望') -> Dict[str, List[str]]:
    """
    根据Level-2验证结果过滤选股

    Args:
        enhanced_results: 带Level-2验证的选股结果
        min_status: 最低接受的状态（默认中性及以上）

    Returns:
        过滤后的选股结果 {策略名: [股票代码列表]}
    """
    from services.level2 import L2ValidationStatus

    status_priority = {
        '强烈建议': 5,
        '建议买入': 4,
        '中性观望': 3,
        '谨慎观望': 2,
        '建议回避': 1
    }

    min_priority = status_priority.get(min_status, 3)

    filtered = {}
    for strategy, stocks in enhanced_results.items():
        filtered[strategy] = []
        for code, l2_result in stocks:
            if l2_result is None:
                # Level-2不可用，保留原股票
                filtered[strategy].append(code)
            else:
                priority = status_priority.get(l2_result.status.value, 0)
                if priority >= min_priority:
                    filtered[strategy].append(code)

    return filtered
