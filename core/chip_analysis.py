import sys


"""
筹码分布分析模块 — 估算市场筹码结构

核心能力：
1. 基于成交量和换手率估算筹码分布
2. 计算主力成本价和散户成本价
3. 识别套牢区和获利区
4. 筹码集中度判断

注意：Tushare 没有直接的筹码分布接口，通过历史量价数据估算。
数据全部来源于 Tushare API，不编造任何数值。
"""

import logging
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from core.tushare_client import ts_call, get_daily
from core.data_validator import (
    validate_dataframe, DataSource, stamp_output, mark_unavailable, require_real_data
)

logger = logging.getLogger(__name__)

# 筹码衰减因子 — 越早的成交量对当前筹码分布影响越小
DECAY_FACTOR = 0.95


@require_real_data
def analyze_chip_distribution(ts_code, lookback_days=120):
    """分析个股筹码分布

    通过最近 N 个交易日的成交量加权价格区间，估算筹码在不同价位的分布。

    Args:
        ts_code: 股票代码（如 600010.SH）
        lookback_days: 回看天数

    Returns:
        dict: 筹码分布分析结果
    """
    end = datetime.now().strftime('%Y%m%d')
    start = (datetime.now() - timedelta(days=lookback_days * 2)).strftime('%Y%m%d')

    df = get_daily(ts_code, start_date=start, end_date=end)
    vd = validate_dataframe(df, DataSource.TUSHARE_DAILY, end,
                            required_fields=['close', 'high', 'low', 'vol'])

    if not vd.is_valid or df.empty:
        return mark_unavailable('chip_distribution',
                                f'{ts_code} 历史数据不足，无法估算筹码分布')

    df = df.sort_values('trade_date').tail(lookback_days).reset_index(drop=True)
    if len(df) < 30:
        return mark_unavailable('chip_distribution',
                                f'{ts_code} 有效交易日不足30天')

    latest_close = float(df.iloc[-1]['close'])

    # 1. 构建筹码分布直方图
    chip_hist = _build_chip_histogram(df)

    # 2. 计算关键价位
    cost_analysis = _calc_cost_levels(chip_hist, latest_close)

    # 3. 套牢盘/获利盘比例
    profit_loss = _calc_profit_loss_ratio(chip_hist, latest_close)

    # 4. 筹码集中度
    concentration = _calc_concentration(chip_hist)

    # 5. 主力成本估算（大单成交加权均价近似）
    main_cost = _estimate_main_cost(ts_code, df)

    result = {
        'code': ts_code,
        'latest_close': latest_close,
        'lookback_days': len(df),
        'chip_levels': cost_analysis,
        'profit_ratio': profit_loss['profit_ratio'],
        'loss_ratio': profit_loss['loss_ratio'],
        'breakeven_ratio': profit_loss['breakeven_ratio'],
        'concentration': concentration,
        'main_cost': main_cost,
        'peak_price': cost_analysis.get('peak_price'),
        'avg_cost': cost_analysis.get('avg_cost'),
    }

    return stamp_output(result, 'tushare:daily+estimated', end)


def _build_chip_histogram(df, bins=100):
    """构建筹码分布直方图

    原理：每天的成交量按衰减因子加权，分配到当天的价格区间内。
    """
    price_min = float(df['low'].min()) * 0.95
    price_max = float(df['high'].max()) * 1.05
    bin_edges = np.linspace(price_min, price_max, bins + 1)
    chip_counts = np.zeros(bins)

    n = len(df)
    for i in range(n):
        row = df.iloc[i]
        low = float(row['low'])
        high = float(row['high'])
        vol = float(row['vol'])
        weight = DECAY_FACTOR ** (n - 1 - i)  # 越近的权重越大

        # 将成交量均匀分配到当日价格区间
        for j in range(bins):
            bin_low = bin_edges[j]
            bin_high = bin_edges[j + 1]
            # 计算当日价格区间与 bin 的重叠比例
            overlap_low = max(low, bin_low)
            overlap_high = min(high, bin_high)
            if overlap_high > overlap_low:
                day_range = high - low if high > low else 0.01
                overlap_ratio = (overlap_high - overlap_low) / day_range
                chip_counts[j] += vol * weight * overlap_ratio

    # 归一化
    total = chip_counts.sum()
    if total > 0:
        chip_counts = chip_counts / total

    bin_centers = (bin_edges[:-1] + bin_edges[1:]) / 2

    return {
        'edges': bin_edges,
        'centers': bin_centers,
        'counts': chip_counts,
        'total_volume': total,
    }


def _calc_cost_levels(chip_hist, latest_close):
    """计算关键成本价位"""
    centers = chip_hist['centers']
    counts = chip_hist['counts']

    # 加权平均成本
    avg_cost = float(np.average(centers, weights=counts)) if counts.sum() > 0 else latest_close

    # 峰值价位（众数 — 筹码最集中的价位）
    peak_idx = int(np.argmax(counts))
    peak_price = float(centers[peak_idx])

    # 90% 筹码成本区间
    cumsum = np.cumsum(counts)
    total = cumsum[-1] if len(cumsum) > 0 else 1
    if total > 0:
        low_5_idx = int(np.searchsorted(cumsum, total * 0.05))
        high_95_idx = int(np.searchsorted(cumsum, total * 0.95))
        cost_range_low = float(centers[min(low_5_idx, len(centers) - 1)])
        cost_range_high = float(centers[min(high_95_idx, len(centers) - 1)])
    else:
        cost_range_low = latest_close * 0.9
        cost_range_high = latest_close * 1.1

    # 50% 筹码成本区间（密集区）
    low_25_idx = int(np.searchsorted(cumsum, total * 0.25))
    high_75_idx = int(np.searchsorted(cumsum, total * 0.75))
    dense_low = float(centers[min(low_25_idx, len(centers) - 1)])
    dense_high = float(centers[min(high_75_idx, len(centers) - 1)])

    return {
        'avg_cost': round(avg_cost, 3),
        'peak_price': round(peak_price, 3),
        'cost_range_90': [round(cost_range_low, 3), round(cost_range_high, 3)],
        'dense_range_50': [round(dense_low, 3), round(dense_high, 3)],
    }


def _calc_profit_loss_ratio(chip_hist, latest_close):
    """计算获利盘/套牢盘比例"""
    centers = chip_hist['centers']
    counts = chip_hist['counts']
    total = counts.sum()
    if total == 0:
        return {'profit_ratio': 0, 'loss_ratio': 0, 'breakeven_ratio': 0}

    # 1% 区间作为平盘波动
    margin = latest_close * 0.01
    profit_mask = centers < (latest_close - margin)
    loss_mask = centers > (latest_close + margin)
    even_mask = ~profit_mask & ~loss_mask

    profit_ratio = round(float(counts[profit_mask].sum() / total) * 100, 1)
    loss_ratio = round(float(counts[loss_mask].sum() / total) * 100, 1)
    breakeven_ratio = round(float(counts[even_mask].sum() / total) * 100, 1)

    return {
        'profit_ratio': profit_ratio,
        'loss_ratio': loss_ratio,
        'breakeven_ratio': breakeven_ratio,
    }


def _calc_concentration(chip_hist):
    """计算筹码集中度

    集中度 = 密集区筹码占比 / 密集区价格宽度占比
    值越大说明筹码越集中
    """
    centers = chip_hist['centers']
    counts = chip_hist['counts']
    total = counts.sum()
    if total == 0:
        return {'score': 0, 'level': 'unknown'}

    # 找到累计占50%的最窄价格区间
    sorted_indices = np.argsort(-counts)  # 从大到小
    cumsum = 0
    selected_prices = []
    for idx in sorted_indices:
        cumsum += counts[idx]
        selected_prices.append(centers[idx])
        if cumsum >= total * 0.5:
            break

    if not selected_prices:
        return {'score': 0, 'level': 'unknown'}

    price_range = max(selected_prices) - min(selected_prices)
    full_range = centers[-1] - centers[0]
    if full_range == 0:
        return {'score': 0, 'level': 'unknown'}

    # 集中度分数 = 50%筹码的价格宽度占比的倒数
    width_ratio = price_range / full_range
    score = round(1.0 / max(width_ratio, 0.01), 2)

    if score > 10:
        level = 'very_high'
    elif score > 5:
        level = 'high'
    elif score > 2:
        level = 'medium'
    else:
        level = 'low'

    return {
        'score': score,
        'level': level,
        'dense_width_pct': round(width_ratio * 100, 1),
    }


def _estimate_main_cost(ts_code, df):
    """估算主力成本

    使用资金流向数据，计算大单/超大单加权均价作为主力成本近似。
    如果无资金流数据，降级使用量价估算。
    """
    if len(df) < 10:
        return mark_unavailable('main_cost', '交易日不足10天')

    # 尝试从资金流向获取主力数据
    start = df.iloc[0]['trade_date']
    end = df.iloc[-1]['trade_date']
    mf = ts_call('moneyflow', ts_code=ts_code, start_date=start, end_date=end)

    vd = validate_dataframe(mf, DataSource.TUSHARE_MONEYFLOW, end)
    if vd.is_valid and not mf.empty and 'net_mf_amount' in mf.columns:
        # 有真实资金流数据
        mf = mf.sort_values('trade_date').reset_index(drop=True)
        merged = df.merge(mf[['trade_date', 'net_mf_amount']],
                          on='trade_date', how='left')

        # 大单净买入量加权均价
        merged['main_net'] = merged['net_mf_amount'].fillna(0)
        net_buy_rows = merged[merged['main_net'] > 0]
        if not net_buy_rows.empty:
            main_cost = float(np.average(
                net_buy_rows['close'].astype(float),
                weights=net_buy_rows['main_net'].astype(float)
            ))
            return {
                'value': round(main_cost, 3),
                'method': 'moneyflow_weighted',
                'confidence': 'medium',
                'data_source': 'tushare:moneyflow',
            }

    # 降级方案：用最近20天量价加权均价
    recent = df.tail(20)
    if not recent.empty:
        vwap = float(np.average(
            recent['close'].astype(float),
            weights=recent['vol'].astype(float)
        ))
        return {
            'value': round(vwap, 3),
            'method': 'vwap_20d',
            'confidence': 'low',
            'data_source': 'tushare:daily',
        }

    return mark_unavailable('main_cost', '数据不足')


@require_real_data
def get_chip_summary(ts_code):
    """获取筹码分布一句话总结（用于嵌入其他分析）"""
    result = analyze_chip_distribution(ts_code, lookback_days=60)

    if not result.get('profit_ratio') and result.get('available') is False:
        return result  # 数据不可用，直接返回

    profit = result.get('profit_ratio', 0)
    peak = result.get('peak_price', 0)
    close = result.get('latest_close', 0)
    conc = result.get('concentration', {})

    # 构建文字总结
    lines = []
    if profit > 80:
        lines.append(f'获利盘{profit}%，多数持有者盈利，上方套牢压力小')
    elif profit > 50:
        lines.append(f'获利盘{profit}%，半数以上盈利，存在获利了结压力')
    else:
        lines.append(f'获利盘仅{profit}%，套牢盘较重，上方压力大')

    if peak and close:
        if close > peak * 1.05:
            lines.append(f'现价{close}在筹码峰值{peak}之上，突破筹码密集区')
        elif close < peak * 0.95:
            lines.append(f'现价{close}在筹码峰值{peak}之下，位于套牢区')
        else:
            lines.append(f'现价{close}接近筹码峰值{peak}，处于争夺区域')

    level = conc.get('level', '')
    if level in ('very_high', 'high'):
        lines.append('筹码集中度高，一旦突破容易形成趋势')
    elif level == 'low':
        lines.append('筹码分散，共识不足，方向不明')

    result['summary'] = '；'.join(lines)
    return result
