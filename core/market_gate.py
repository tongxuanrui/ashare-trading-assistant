# -*- coding: utf-8 -*-
"""
市场门控 v1.0
用于v5.2前置检查: ATTACK(进攻) / CAUTIOUS(谨慎) / DEFEND(防守)
用法:
    from core.market_gate import check_market_gate
    signal = check_market_gate()
    if signal == 'DEFEND': 跳过选股 + 提醒减仓
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.tushare_proxy import get_proxy
import json, os
from datetime import datetime

# 上证/深证/创业板 tushare代码
INDICES = {
    '上证': '000001.SH',
    '深证': '399001.SZ',
    '创业板': '399006.SZ',
}

CACHE_FILE = './.market_gate.json'


def _get_index_data(ts_code, days=60):
    """获取指数日线"""
    pro = get_proxy()
    df = pro.index_daily(ts_code=ts_code, limit=days)
    if df is None or len(df) < 20:
        return None
    df = df.sort_values('trade_date')
    closes = [float(v) for v in df['close'].values]
    ma20 = sum(closes[-20:]) / 20
    ma60 = sum(closes) / len(closes) if len(closes) < 60 else sum(closes[-60:]) / 60
    latest = closes[-1]
    high30 = max(closes[-30:])
    return {
        'close': latest,
        'ma20': ma20,
        'ma60': ma60,
        'high30': high30,
        'pct_ma20': (latest - ma20) / ma20 * 100,
        'pct_ma60': (latest - ma60) / ma60 * 100,
    }


def check_market_gate(force_refresh=False):
    """
    v1.2 基于回测优化: 只用趋势破位判断 不猜顶
    返回: ATTACK / CAUTIOUS / DEFEND
    """
    if not force_refresh and os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, 'r') as f:
                cached = json.load(f)
            age = (datetime.now() - datetime.fromisoformat(cached['ts'])).seconds
            if age < 600:
                return cached['signal'], cached['detail'], cached['reasons']
        except: pass

    results = {}
    reasons = []
    danger_count = 0

    for name, ts_code in INDICES.items():
        data = _get_index_data(ts_code)
        if data is None:
            continue
        results[name] = data

        close = data['close']
        ma60 = data['ma60']
        pma20 = data['pct_ma20']
        high30 = data['high30']

        # 信号1: 趋势破位 (权重最高)
        if close < ma60:
            reasons.append(f"{name}跌破MA60(趋势破位)")
            danger_count += 6
        if pma20 < -2:
            reasons.append(f"{name}破MA20({pma20:.1f}%)")
            danger_count += 3

        # 信号2: 极度超买 (追高风险)
        if pma20 > 20:
            reasons.append(f"{name}极度偏离MA20({pma20:.1f}%)")
            danger_count += 2

        # 信号3: 前高遇阻 (只用于注意到非减仓)
        resistance_pct = (close - high30) / high30 * 100
        if -4 < resistance_pct < 0:
            reasons.append(f"{name}碰前高{high30:.0f}(距{resistance_pct:.1f}%)")
            danger_count += 1

    # 输出信号 (v1.3 回测优化: DEF≥7 CAU≥3)
    if danger_count >= 7:
        signal = 'DEFEND'
        detail = '趋势破位 减仓50%或空仓'
    elif danger_count >= 3:
        signal = 'CAUTIOUS'
        detail = '风险偏高 不建新仓 控制仓位'
    else:
        signal = 'ATTACK'
        detail = '趋势健康 正常选股建仓'

    # 缓存
    cached = {'signal': signal, 'detail': detail, 'reasons': reasons,
              'results': {k: {'close': v['close'], 'ma20': round(v['ma20'], 1),
                               'pct_ma20': round(v['pct_ma20'], 1)}
                          for k, v in results.items()},
              'ts': datetime.now().isoformat()}
    try:
        with open(CACHE_FILE, 'w') as f:
            json.dump(cached, f, ensure_ascii=False, default=str)
    except:
        pass

    return signal, detail, reasons


if __name__ == '__main__':
    sig, detail, reasons = check_market_gate(force_refresh=True)
    print(f'大盘门控: {sig}')
    print(f'  {detail}')
    for r in reasons:
        print(f'  · {r}')
