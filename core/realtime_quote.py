# -*- coding: utf-8 -*-
"""
实时股票查询接口 - 强制使用 rt_k 接口
P0级红线：盘中监控全部使用实时接口（rt_k + moneyflow），禁止用日线接口
"""
import sys
sys.path.insert(0, '.')

from datetime import datetime
from core.tushare_proxy import get_proxy

def get_realtime_quote(ts_code):
    """
    获取股票实时行情 - 强制使用 rt_k 接口
    
    Args:
        ts_code: 股票代码，如 '002261.SZ'
    
    Returns:
        dict: 实时行情数据
    """
    pro = get_proxy()
    
    # 强制使用 rt_k 接口获取实时数据
    df = pro.rt_k(ts_code=ts_code)
    
    if df.empty:
        return None
    
    row = df.iloc[0]
    
    # rt_k 接口返回的字段和 daily 不同，需要手动计算涨跌幅
    close = float(row['close'])
    pre_close = float(row['pre_close'])
    change = close - pre_close
    pct_chg = (change / pre_close) * 100 if pre_close != 0 else 0
    
    return {
        'ts_code': ts_code,
        'name': row.get('name', ''),
        'trade_time': row.get('trade_time', ''),
        'open': float(row['open']),
        'high': float(row['high']),
        'low': float(row['low']),
        'close': close,
        'pre_close': pre_close,
        'change': change,
        'pct_chg': pct_chg,
        'vol': float(row['vol']),
        'amount': float(row['amount']),
    }

def get_realtime_moneyflow(ts_code):
    """
    获取最近一个已完成交易日的资金流向。

    Tushare moneyflow 是日级接口，不是盘中实时接口；返回值显式标注
    ``is_realtime=False``，避免调用方把它当作实时主力流向。
    
    Args:
        ts_code: 股票代码，如 '002261.SZ'
    
    Returns:
        dict: 实时资金流向数据
    """
    pro = get_proxy()
    
    # 使用 moneyflow 接口获取资金流向
    df = pro.moneyflow(ts_code=ts_code)
    
    if df.empty:
        return None
    
    row = df.sort_values("trade_date", ascending=False).iloc[0]
    return {
        'ts_code': ts_code,
        'trade_date': row.get('trade_date', ''),
        'buy_sm_amount': float(row.get('buy_sm_amount', 0)),
        'sell_sm_amount': float(row.get('sell_sm_amount', 0)),
        'buy_md_amount': float(row.get('buy_md_amount', 0)),
        'sell_md_amount': float(row.get('sell_md_amount', 0)),
        'buy_lg_amount': float(row.get('buy_lg_amount', 0)),
        'sell_lg_amount': float(row.get('sell_lg_amount', 0)),
        'buy_elg_amount': float(row.get('buy_elg_amount', 0)),
        'sell_elg_amount': float(row.get('sell_elg_amount', 0)),
        'net_mf_amount': float(row.get('net_mf_amount', 0)),
        'net_mf_rate': float(row.get('net_mf_rate', 0)),
        'is_realtime': False,
        'data_scope': 'completed_daily_moneyflow',
    }

def is_trade_time():
    """检查当前是否为交易时间"""
    now = datetime.now()
    weekday = now.weekday()
    hour = now.hour
    minute = now.minute
    
    # 周末不交易
    if weekday >= 5:
        return False
    
    # 交易时段：9:30-11:30, 13:00-15:00
    time_val = hour * 100 + minute
    if (930 <= time_val <= 1130) or (1300 <= time_val <= 1500):
        return True
    
    return False

def get_stock_data(ts_code, use_realtime=True):
    """
    获取股票数据 - 自动判断使用实时或历史接口
    
    Args:
        ts_code: 股票代码
        use_realtime: 是否优先使用实时接口
    
    Returns:
        dict: 股票数据
    """
    if use_realtime and is_trade_time():
        # 交易时间强制使用实时接口
        return get_realtime_quote(ts_code)
    else:
        # 非交易时间可以使用日线接口
        pro = get_proxy()
        df = pro.daily(ts_code=ts_code, limit=1)
        if df.empty:
            return None
        row = df.iloc[0]
        return {
            'ts_code': ts_code,
            'trade_date': row.get('trade_date', ''),
            'open': float(row['open']),
            'high': float(row['high']),
            'low': float(row['low']),
            'close': float(row['close']),
            'pre_close': float(row['pre_close']),
            'change': float(row['change']),
            'pct_chg': float(row['pct_chg']),
            'vol': float(row['vol']),
            'amount': float(row['amount']),
        }

if __name__ == "__main__":
    # 测试实时查询
    print("=== 测试实时查询接口 ===")
    print(f"当前时间: {datetime.now()}")
    print(f"是否交易时间: {is_trade_time()}")
    print()
    
    # 查询拓维信息实时数据
    code = "002261.SZ"
    print(f"查询 {code} 实时数据:")
    data = get_realtime_quote(code)
    if data:
        print(f"  现价: {data['close']:.2f}元")
        print(f"  涨跌: {data['pct_chg']:+.2f}%")
        print(f"  成交: {data['amount']/10000:.0f}万元")
    else:
        print("  查询失败")
