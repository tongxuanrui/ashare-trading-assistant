import sys


"""
事件驱动分析模块 — 追踪公告/业绩/政策事件对股价的影响

核心能力：
1. 业绩预告/快报追踪 — 超预期/低于预期信号
2. 重要公告监控 — 增减持/股权激励/重大合同
3. 财报日历提醒 — 提前预警即将披露的财报
4. 事件影响量化 — 事件后N日涨跌幅统计
5. 股息价值分析 — 高股息标的的防御价值

所有数据来源于 Tushare 公开接口，不编造事件或预测。
"""

import logging
from datetime import datetime, timedelta

import pandas as pd

from core.tushare_client import ts_call
from core.data_validator import (
    require_real_data, stamp_output, mark_unavailable,
    validate_dataframe, DataSource
)

logger = logging.getLogger(__name__)


# ────────────────────────── 业绩追踪 ──────────────────────────

@require_real_data
def check_earnings_surprise(ts_code, recent_quarters=4):
    """检查业绩超预期/低于预期

    使用 forecast (业绩预告) 和 express (业绩快报) 接口。
    比较实际 vs 预告偏差，判断预期差。

    Args:
        ts_code: 股票代码
        recent_quarters: 查看最近几个季度

    Returns:
        dict: 业绩事件分析
    """
    today = datetime.now().strftime('%Y%m%d')
    start = (datetime.now() - timedelta(days=365 * 2)).strftime('%Y%m%d')

    # 1. 业绩预告
    forecast = ts_call('forecast', ts_code=ts_code,
                       fields='ts_code,ann_date,end_date,type,p_change_min,p_change_max,summary')
    vd_fc = validate_dataframe(forecast, DataSource.TUSHARE_DAILY, today)

    # 2. 业绩快报
    express = ts_call('express', ts_code=ts_code,
                      fields='ts_code,ann_date,end_date,revenue,operate_profit,total_profit,n_income,yoy_net_profit')

    events = []

    if vd_fc.is_valid and not forecast.empty:
        forecast = forecast.sort_values('ann_date', ascending=False).head(recent_quarters)
        for _, row in forecast.iterrows():
            event_type = str(row.get('type', ''))
            pmin = row.get('p_change_min')
            pmax = row.get('p_change_max')

            # 判断预期差方向
            if event_type in ('预增', '续盈', '略增', '扭亏'):
                direction = 'positive'
                impact = 'bullish'
            elif event_type in ('预减', '续亏', '略减', '首亏', '增亏'):
                direction = 'negative'
                impact = 'bearish'
            else:
                direction = 'neutral'
                impact = 'neutral'

            events.append({
                'date': str(row.get('ann_date', '')),
                'period': str(row.get('end_date', '')),
                'type': 'forecast',
                'detail': event_type,
                'change_range': [
                    float(pmin) if pd.notna(pmin) else None,
                    float(pmax) if pd.notna(pmax) else None,
                ],
                'direction': direction,
                'impact': impact,
                'summary': str(row.get('summary', ''))[:200],
            })

    if not express.empty:
        express = express.sort_values('ann_date', ascending=False).head(recent_quarters)
        for _, row in express.iterrows():
            yoy = row.get('yoy_net_profit')
            if pd.notna(yoy):
                yoy = float(yoy)
                if yoy > 30:
                    impact = 'bullish'
                elif yoy > 0:
                    impact = 'mildly_bullish'
                elif yoy > -30:
                    impact = 'mildly_bearish'
                else:
                    impact = 'bearish'
            else:
                yoy = None
                impact = 'unknown'

            events.append({
                'date': str(row.get('ann_date', '')),
                'period': str(row.get('end_date', '')),
                'type': 'express',
                'yoy_net_profit': yoy,
                'revenue': float(row['revenue']) if pd.notna(row.get('revenue')) else None,
                'impact': impact,
            })

    return stamp_output({
        'code': ts_code,
        'events': events,
        'event_count': len(events),
    }, 'tushare:forecast+express', today)


# ────────────────────────── 股东增减持追踪 ──────────────────────────

@require_real_data
def check_holder_changes(ts_code, lookback_days=90):
    """检查大股东/高管增减持

    Args:
        ts_code: 股票代码
        lookback_days: 回看天数

    Returns:
        dict: 增减持事件
    """
    end = datetime.now().strftime('%Y%m%d')
    start = (datetime.now() - timedelta(days=lookback_days)).strftime('%Y%m%d')

    # 大股东增减持
    stk_holdertrade = ts_call('stk_holdertrade', ts_code=ts_code,
                              start_date=start, end_date=end)

    events = []
    net_change_shares = 0

    if not stk_holdertrade.empty:
        for _, row in stk_holdertrade.iterrows():
            in_de = str(row.get('in_de', ''))
            vol = float(row.get('vol', 0) or 0)
            price = float(row.get('price', 0) or 0)

            if '增持' in in_de:
                net_change_shares += vol
                action = 'increase'
            elif '减持' in in_de:
                net_change_shares -= vol
                action = 'decrease'
            else:
                action = 'other'

            events.append({
                'date': str(row.get('ann_date', '')),
                'holder': str(row.get('holder_name', '')),
                'action': action,
                'shares': vol,
                'price': price,
                'after_shares': float(row.get('after_share', 0) or 0),
            })

    # 判断信号方向
    if net_change_shares > 0:
        signal = 'net_increase'
        impact = '净增持，大股东看好'
    elif net_change_shares < 0:
        signal = 'net_decrease'
        impact = '净减持，注意风险'
    else:
        signal = 'none'
        impact = '无明显增减持動向'

    return stamp_output({
        'code': ts_code,
        'events': events,
        'net_change_shares': net_change_shares,
        'signal': signal,
        'impact': impact,
    }, 'tushare:stk_holdertrade', end)


# ────────────────────────── 财报日历提醒 ──────────────────────────

@require_real_data
def get_upcoming_disclosures(watchlist=None, days_ahead=30):
    """获取即将披露财报的股票

    Args:
        watchlist: 关注列表 ['600010.SH', ...]
        days_ahead: 提前提醒天数

    Returns:
        dict: 即将披露清单
    """
    today = datetime.now().strftime('%Y%m%d')
    end = (datetime.now() + timedelta(days=days_ahead)).strftime('%Y%m%d')

    # 用最近的季报期
    now = datetime.now()
    year = now.year
    if now.month <= 4:
        period = f'{year - 1}1231'
    elif now.month <= 8:
        period = f'{year}0630'
    elif now.month <= 10:
        period = f'{year}0930'
    else:
        period = f'{year}1231'

    result = ts_call('disclosure_date', end_date=period,
                     fields='ts_code,end_date,pre_date,actual_date')

    if result.empty:
        return stamp_output({
            'upcoming': [],
            'period': period,
        }, 'tushare:disclosure_date', today)

    # 过滤未来 N 天内要披露的
    upcoming = []
    for _, row in result.iterrows():
        code = str(row['ts_code'])
        if watchlist and code not in watchlist:
            continue

        pre_date = str(row.get('pre_date', ''))
        actual_date = str(row.get('actual_date', ''))
        disc_date = actual_date if actual_date else pre_date

        if disc_date and today <= disc_date <= end:
            upcoming.append({
                'code': code,
                'period': str(row.get('end_date', '')),
                'expected_date': disc_date,
                'is_confirmed': bool(actual_date),
            })

    # 按日期排序
    upcoming.sort(key=lambda x: x['expected_date'])

    return stamp_output({
        'upcoming': upcoming,
        'period': period,
        'total': len(upcoming),
    }, 'tushare:disclosure_date', today)


# ────────────────────────── 股息价值分析 ──────────────────────────

@require_real_data
def analyze_dividend_value(ts_code):
    """分析股息价值（防御性指标）

    对于周期股，高股息是重要的安全垫。

    Args:
        ts_code: 股票代码

    Returns:
        dict: 股息率、连续分红年数、股息价值评级
    """
    today = datetime.now().strftime('%Y%m%d')

    # 获取分红历史
    dividend = ts_call('dividend', ts_code=ts_code,
                       fields='ts_code,end_date,ann_date,div_proc,stk_div,cash_div,cash_div_tax,ex_date')

    if dividend.empty:
        return mark_unavailable('dividend_value', f'{ts_code} 无分红记录')

    # 获取当前价格
    basic = ts_call('daily_basic', ts_code=ts_code, trade_date='',
                    fields='ts_code,trade_date,close,total_mv,pe,pb')

    dividend = dividend.sort_values('end_date', ascending=False)

    # 分析连续分红年数
    years_with_div = dividend[dividend['cash_div'].fillna(0) > 0]['end_date'].apply(
        lambda x: str(x)[:4]
    ).unique()
    consecutive_years = len(years_with_div)

    # 最近一次现金分红
    cash_rows = dividend[dividend['cash_div'].fillna(0) > 0]
    if cash_rows.empty:
        last_cash_div = 0
    else:
        last_cash_div = float(cash_rows.iloc[0]['cash_div'])

    # 当前股息率
    if not basic.empty:
        latest_close = float(basic.iloc[0]['close'])
        dividend_yield = (last_cash_div / latest_close * 100) if latest_close > 0 else 0
        pe = float(basic.iloc[0].get('pe', 0) or 0)
        pb = float(basic.iloc[0].get('pb', 0) or 0)
    else:
        dividend_yield = 0
        latest_close = 0
        pe = 0
        pb = 0

    # 评级
    if dividend_yield >= 5 and consecutive_years >= 5:
        rating = 'excellent'
        advice = '高股息+持续分红，防御价值突出'
    elif dividend_yield >= 3 and consecutive_years >= 3:
        rating = 'good'
        advice = '股息率不错，具备一定防御价值'
    elif dividend_yield >= 1:
        rating = 'fair'
        advice = '有分红但股息率一般'
    else:
        rating = 'poor'
        advice = '股息率低或不稳定，防御价值有限'

    return stamp_output({
        'code': ts_code,
        'dividend_yield': round(dividend_yield, 2),
        'last_cash_div_per_share': last_cash_div,
        'consecutive_years': consecutive_years,
        'latest_close': latest_close,
        'pe': round(pe, 2),
        'pb': round(pb, 2),
        'rating': rating,
        'advice': advice,
        'recent_dividends': [
            {
                'period': str(row.get('end_date', '')),
                'cash_div': float(row.get('cash_div', 0) or 0),
                'stk_div': float(row.get('stk_div', 0) or 0),
            }
            for _, row in cash_rows.head(5).iterrows()
        ] if not cash_rows.empty else [],
    }, 'tushare:dividend+daily_basic', today)


# ────────────────────────── 事件影响量化 ──────────────────────────

@require_real_data
def measure_event_impact(ts_code, event_date, event_desc='', days_after=5):
    """量化特定事件对股价的影响

    计算事件发生后 1/3/5 日的涨跌幅，与同期大盘对比。

    Args:
        ts_code: 股票代码
        event_date: 事件日期 YYYYMMDD
        event_desc: 事件描述
        days_after: 追踪天数

    Returns:
        dict: 事件后表现
    """
    start = event_date
    end = (datetime.strptime(event_date, '%Y%m%d') + timedelta(days=days_after * 2)).strftime('%Y%m%d')

    # 个股数据
    stock_df = ts_call('daily', ts_code=ts_code, start_date=start, end_date=end,
                       fields='ts_code,trade_date,close,pct_chg')
    if stock_df.empty or len(stock_df) < 2:
        return mark_unavailable('event_impact', f'{ts_code} 事件后数据不足')

    stock_df = stock_df.sort_values('trade_date').reset_index(drop=True)

    # 大盘数据（对比基准）
    idx_df = ts_call('index_daily', ts_code='000001.SH', start_date=start, end_date=end,
                     fields='trade_date,close,pct_chg')
    idx_df = idx_df.sort_values('trade_date').reset_index(drop=True) if not idx_df.empty else pd.DataFrame()

    base_close = float(stock_df.iloc[0]['close'])
    results = {}

    for n in [1, 3, 5]:
        if len(stock_df) > n:
            stock_chg = (float(stock_df.iloc[n]['close']) - base_close) / base_close * 100
        else:
            stock_chg = None

        if not idx_df.empty and len(idx_df) > n:
            idx_base = float(idx_df.iloc[0]['close'])
            idx_chg = (float(idx_df.iloc[n]['close']) - idx_base) / idx_base * 100
        else:
            idx_chg = None

        excess = round(stock_chg - idx_chg, 2) if stock_chg is not None and idx_chg is not None else None
        results[f'{n}d'] = {
            'stock_chg': round(stock_chg, 2) if stock_chg is not None else None,
            'index_chg': round(idx_chg, 2) if idx_chg is not None else None,
            'excess_return': excess,
        }

    return stamp_output({
        'code': ts_code,
        'event_date': event_date,
        'event_desc': event_desc,
        'impact': results,
    }, 'tushare:daily+index_daily', end)
