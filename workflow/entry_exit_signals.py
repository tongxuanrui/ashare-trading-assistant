#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
买卖点提示器 - 基于技术指标给出买卖建议
"""

import os
import sys
import logging
from datetime import datetime, timedelta
from pathlib import Path

import tushare as ts
import pandas as pd

TUSHARE_TOKEN = os.getenv('TUSHARE_TOKEN', '')
WORKSPACE = Path(__file__).parent.resolve()
LOG_DIR = WORKSPACE / 'logs'

LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s')
logger = logging.getLogger(__name__)

if not TUSHARE_TOKEN:
    logger.error('TUSHARE_TOKEN 未设置')
    sys.exit(1)

pro = ts.pro_api(TUSHARE_TOKEN)

def calc_ma(prices, period):
    """计算均线"""
    if len(prices) < period:
        return None
    return prices.tail(period).mean()

def calc_macd(prices):
    """计算MACD"""
    if len(prices) < 26:
        return None, None
    ema12 = prices.ewm(span=12).mean()
    ema26 = prices.ewm(span=26).mean()
    dif = ema12 - ema26
    dea = dif.ewm(span=9).mean()
    return dif.iloc[-1], dea.iloc[-1]

def calc_rsi(prices, period=6):
    """计算RSI"""
    if len(prices) < period + 1:
        return None
    deltas = prices.diff()
    seed = deltas[:period+1]
    up = seed[seed >= 0].sum() / period
    down = -seed[seed < 0].sum() / period
    rs = up / down if down != 0 else 0
    return 100 - 100 / (1 + rs)

def get_stock_data(ts_code, days=60):
    """获取股票数据"""
    end_date = datetime.now().strftime('%Y%m%d')
    start_date = (datetime.now() - timedelta(days=days+30)).strftime('%Y%m%d')

    try:
        df = pro.daily(ts_code=ts_code, start_date=start_date, end_date=end_date)
        return df.sort_values('trade_date').tail(days)
    except Exception as e:
        logger.error(f'获取数据失败: {e}')
        return pd.DataFrame()

def check_buy_signals(df):
    """检查买入信号"""
    if len(df) < 30:
        return []

    signals = []
    current = df.iloc[-1]
    prices = df['close']

    # 信号1: 回调到MA20附近
    ma20 = calc_ma(prices, 20)
    if ma20 and abs(current['close'] - ma20) / ma20 < 0.02:
        signals.append('回调到MA20附近')

    # 信号2: MACD金叉
    dif, dea = calc_macd(prices)
    if dif and dea:
        prev_dif, prev_dea = calc_macd(prices[:-1])
        if prev_dif and prev_dea and prev_dif < prev_dea and dif > dea:
            signals.append('MACD金叉')

    # 信号3: RSI从超卖区回升
    rsi = calc_rsi(prices)
    if rsi and 30 < rsi < 50:
        signals.append('RSI从超卖区回升')

    # 信号4: 成交量放大
    if len(df) >= 5:
        avg_vol = df['vol'].tail(5).mean()
        if current['vol'] > avg_vol * 1.5:
            signals.append('成交量放大')

    return signals

def check_sell_signals(df):
    """检查卖出信号"""
    if len(df) < 30:
        return []

    signals = []
    current = df.iloc[-1]
    prices = df['close']

    # 信号1: MACD死叉
    dif, dea = calc_macd(prices)
    if dif and dea:
        prev_dif, prev_dea = calc_macd(prices[:-1])
        if prev_dif and prev_dea and prev_dif > prev_dea and dif < dea:
            signals.append('MACD死叉')

    # 信号2: RSI超买
    rsi = calc_rsi(prices)
    if rsi and rsi > 70:
        signals.append('RSI超买(>70)')

    # 信号3: 成交量萎缩
    if len(df) >= 5:
        avg_vol = df['vol'].tail(5).mean()
        if current['vol'] < avg_vol * 0.6:
            signals.append('成交量萎缩')

    # 信号4: 跌破MA20
    ma20 = calc_ma(prices, 20)
    if ma20 and current['close'] < ma20:
        signals.append('跌破MA20')

    return signals

def analyze_stock(ts_code):
    """分析单只股票"""
    logger.info(f'分析 {ts_code}...')

    df = get_stock_data(ts_code)
    if df.empty:
        return None

    buy_signals = check_buy_signals(df)
    sell_signals = check_sell_signals(df)

    current_price = df.iloc[-1]['close']
    ma20 = calc_ma(df['close'], 20)
    stop_loss = current_price * 0.95 if ma20 is None else min(current_price * 0.95, ma20 * 0.98)

    return {
        'code': ts_code,
        'price': current_price,
        'buy_signals': buy_signals,
        'sell_signals': sell_signals,
        'stop_loss': stop_loss
    }

def generate_report(result):
    """生成报告"""
    if not result:
        return '无数据'

    report = f"# {result['code']} 买卖点分析\n\n"
    report += f"当前价格: {result['price']:.2f}元\n\n"

    if result['buy_signals']:
        report += f"## ✅ 买入信号 ({len(result['buy_signals'])}个)\n"
        for signal in result['buy_signals']:
            report += f"- {signal}\n"
        report += f"\n建议: 可考虑建仓，止损位 {result['stop_loss']:.2f}元\n\n"
    else:
        report += f"## ❌ 买入信号 (0个)\n\n"

    if result['sell_signals']:
        report += f"## ⚠️ 卖出信号 ({len(result['sell_signals'])}个)\n"
        for signal in result['sell_signals']:
            report += f"- {signal}\n"
        report += f"\n建议: 考虑减仓或观望\n"
    else:
        report += f"## ✅ 卖出信号 (0个)\n"

    return report

def main():
    if len(sys.argv) < 2:
        print('用法: python entry_exit_signals.py 股票代码')
        print('示例: python entry_exit_signals.py 600010.SH')
        sys.exit(1)

    ts_code = sys.argv[1]
    result = analyze_stock(ts_code)
    report = generate_report(result)
    print(report)

if __name__ == '__main__':
    main()
