import sys


"""
技术指标计算 — 全项目唯一实现

所有模块统一使用此文件的指标函数，不再各自重复实现。
支持: MA, EMA, RSI, MACD, KDJ, ATR, Bollinger Bands, CCI
"""

import pandas as pd
import numpy as np


# ============ 均线 ============

def calc_ma(series, period):
    """简单移动平均线
    Args:
        series: pd.Series 价格序列
        period: 周期
    Returns:
        float or None: 最新值
    """
    if len(series) < period:
        return None
    return series.tail(period).mean()


def calc_ma_series(series, period):
    """返回完整 MA 序列"""
    return series.rolling(window=period).mean()


def calc_ema(series, span):
    """指数移动平均线"""
    return series.ewm(span=span, adjust=False).mean()


# ============ MACD ============

def calc_macd(close, fast=12, slow=26, signal=9):
    """MACD 指标
    Returns:
        tuple: (dif, dea, hist) 最新值。数据不足返回 (None, None, None)
    """
    if len(close) < slow:
        return None, None, None
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    dif = ema_fast - ema_slow
    dea = dif.ewm(span=signal, adjust=False).mean()
    hist = (dif - dea) * 2
    return dif.iloc[-1], dea.iloc[-1], hist.iloc[-1]


def calc_macd_series(close, fast=12, slow=26, signal=9):
    """返回完整 MACD 序列 DataFrame"""
    if len(close) < slow:
        return pd.DataFrame()
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    dif = ema_fast - ema_slow
    dea = dif.ewm(span=signal, adjust=False).mean()
    hist = (dif - dea) * 2
    return pd.DataFrame({'dif': dif, 'dea': dea, 'hist': hist})


# ============ RSI ============

def calc_rsi(close, period=6):
    """RSI 相对强弱指标
    Returns:
        float or None: 最新 RSI 值 (0-100)
    """
    if len(close) < period + 1:
        return None
    deltas = close.diff().dropna()
    gains = deltas.clip(lower=0)
    losses = (-deltas.clip(upper=0))
    avg_gain = gains.rolling(window=period).mean().iloc[-1]
    avg_loss = losses.rolling(window=period).mean().iloc[-1]
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def calc_rsi_series(close, period=14):
    """返回完整 RSI 序列"""
    deltas = close.diff()
    gains = deltas.clip(lower=0)
    losses = (-deltas.clip(upper=0))
    avg_gain = gains.rolling(window=period).mean()
    avg_loss = losses.rolling(window=period).mean()
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


# ============ KDJ ============

def calc_kdj(high, low, close, n=9, m1=3, m2=3):
    """KDJ 随机指标
    Returns:
        tuple: (K, D, J) 最新值。数据不足返回 (None, None, None)
    """
    if len(close) < n:
        return None, None, None
    lowest_low = low.rolling(window=n).min()
    highest_high = high.rolling(window=n).max()
    denom = highest_high - lowest_low
    denom = denom.replace(0, np.nan)
    rsv = (close - lowest_low) / denom * 100
    k = rsv.ewm(com=m1 - 1, adjust=False).mean()
    d = k.ewm(com=m2 - 1, adjust=False).mean()
    j = 3 * k - 2 * d
    return k.iloc[-1], d.iloc[-1], j.iloc[-1]


# ============ ATR ============

def calc_atr(high, low, close, period=14):
    """平均真实波幅 ATR
    Returns:
        float or None: 最新 ATR 值
    """
    if len(close) < period + 1:
        return None
    prev_close = close.shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(window=period).mean()
    return atr.iloc[-1]


# ============ 布林带 ============

def calc_bollinger(close, period=20, std_dev=2):
    """布林带
    Returns:
        tuple: (upper, middle, lower) 最新值
    """
    if len(close) < period:
        return None, None, None
    middle = close.rolling(window=period).mean()
    std = close.rolling(window=period).std()
    upper = middle + std_dev * std
    lower = middle - std_dev * std
    return upper.iloc[-1], middle.iloc[-1], lower.iloc[-1]


# ============ CCI ============

def calc_cci(high, low, close, period=14):
    """CCI 顺势指标
    Returns:
        float or None
    """
    if len(close) < period:
        return None
    tp = (high + low + close) / 3
    ma = tp.rolling(window=period).mean()
    md = tp.rolling(window=period).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    cci = (tp - ma) / (0.015 * md)
    return cci.iloc[-1]


# ============ 辅助函数 ============

def enrich_daily_data(df):
    """为日线 DataFrame 自动添加常用技术指标列
    Args:
        df: 含 close/high/low/vol 列的 DataFrame（已按 trade_date 升序排列）
    Returns:
        df: 原 DataFrame 增加 ma5/ma10/ma20/ma60/vol_ma5/high_60d 列
    """
    if df.empty:
        return df
    df = df.copy()
    df['ma5'] = calc_ma_series(df['close'], 5)
    df['ma10'] = calc_ma_series(df['close'], 10)
    df['ma20'] = calc_ma_series(df['close'], 20)
    df['ma60'] = calc_ma_series(df['close'], 60)
    df['vol_ma5'] = calc_ma_series(df['vol'], 5)
    df['high_60d'] = df['high'].rolling(60).max()
    return df
