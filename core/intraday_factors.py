"""做T因子 — VWAP偏离度 + L2大单同步率 + 日内振幅"""
import sqlite3, datetime
from core.l2_pg import connect_compat

def calc_vwap(code: str, current_price: float) -> dict:
    """从l2_trans计算日内逐笔VWAP"""
    today = datetime.date.today().isoformat()
    c = connect_compat()
    cur = c.cursor()
    cur.execute("""SELECT SUM(trade_price*trade_volume)/NULLIF(SUM(trade_volume),0) as vwap,
        SUM(trade_volume) as total_vol FROM l2_trans 
        WHERE code=? AND trade_date=? AND trade_price > 0""", (code, today))
    r = cur.fetchone()
    c.close()
    
    if not r or not r[0]:
        return {'vwap': 0, 'vwap_pct': 0, 'bias': '数据不足'}
    
    vwap = r[0]
    total_vol = r[1] or 0
    pct = round((current_price - vwap) / vwap * 100, 2) if vwap else 0
    
    # 偏离度判断
    if pct > 1.5: bias = '偏贵(先卖后买)'
    elif pct < -1.5: bias = '便宜(先买后卖)'
    elif pct > 0: bias = '略高'
    elif pct < 0: bias = '略低'
    else: bias = '均价'
    
    return {'vwap': round(vwap, 2), 'vwap_pct': pct, 'bias': bias, 'total_vol': total_vol}


def calc_big_order_sync(code: str, lookback: int = 10) -> dict:
    """最近N笔大单(单价*数量>=30万)的B/S分布"""
    today = datetime.date.today().isoformat()
    c = connect_compat()
    cur = c.cursor()
    
    # 取最近大单
    cur.execute("""SELECT bs_flag, trade_price*trade_volume as amount FROM l2_trans 
        WHERE code=? AND trade_date=? AND trade_price*trade_volume >= 300000 AND trade_price > 0
        ORDER BY id DESC LIMIT ?""", (code, today, lookback * 3))
    rows = cur.fetchall()
    c.close()
    
    if len(rows) < lookback:
        return {'sync_rate': 0, 'b_count': 0, 's_count': 0, 'label': '大单不足'}
    
    rows = rows[:lookback]  # 取最近N笔
    b_count = sum(1 for r in rows if r[0] == 'B')
    s_count = sum(1 for r in rows if r[0] == 'S')
    sync_rate = round(b_count / lookback, 2)
    
    if sync_rate >= 0.7: label = '偏多(大单买入为主)'
    elif sync_rate <= 0.3: label = '偏空(大单卖出为主)'
    elif sync_rate > 0.55: label = '略偏多'
    elif sync_rate < 0.45: label = '略偏空'
    else: label = '多空均衡'
    
    return {'sync_rate': sync_rate, 'b_count': b_count, 's_count': s_count, 'label': label}


def calc_amplitude(code: str) -> dict:
    """近5日日内振幅统计"""
    c = sqlite3.connect('file:./data/openclaw.db?mode=ro', uri=True)
    cur = c.cursor()
    cur.execute("""SELECT trade_date, open, high, low, close FROM cache_daily 
        WHERE code=? ORDER BY trade_date DESC LIMIT 6""", (code,))
    rows = cur.fetchall()
    c.close()
    
    if len(rows) < 2:
        return {'amp_today': 0, 'amp_5d_avg': 0, 'tradable': False}
    
    # 今日振幅
    amp_today = round((rows[0][2] - rows[0][3]) / rows[0][4] * 100, 1) if rows[0][4] else 0
    
    # 5日均振幅
    amps = []
    for i in range(min(5, len(rows))):
        if rows[i][4]:  # close
            amps.append((rows[i][2] - rows[i][3]) / rows[i][4] * 100)  # (high-low)/close
    amp_5d = round(sum(amps) / len(amps), 1) if amps else 0
    
    return {
        'amp_today': amp_today,
        'amp_5d_avg': amp_5d,
        'tradable': amp_5d >= 3  # 日均振幅>=3%才值得做T
    }


def pack_intraday_data(code: str, current_price: float) -> dict:
    """打包做T因子,供K2.6数据包使用"""
    vwap = calc_vwap(code, current_price)
    sync = calc_big_order_sync(code)
    amp = calc_amplitude(code)
    
    return {
        'vwap': vwap.get('vwap', 0),
        'vwap_pct': vwap.get('vwap_pct', 0),
        'vwap_bias': vwap.get('bias', '?'),
        'syn_rate': sync.get('sync_rate', 0),
        'syn_b': sync.get('b_count', 0),
        'syn_s': sync.get('s_count', 0),
        'syn_label': sync.get('label', '?'),
        'amp_today': amp.get('amp_today', 0),
        'amp_5d': amp.get('amp_5d_avg', 0),
        't_tradable': amp.get('tradable', False),
        # 综合判断
        'direction': _t_direction(vwap, sync, amp),
    }


def _t_direction(vwap: dict, sync: dict, amp: dict) -> str:
    """综合做T方向建议"""
    if not amp.get('tradable', False):
        return '振幅不足,不建议做T'
    
    pct = vwap.get('vwap_pct', 0)
    rate = sync.get('sync_rate', 0.5)
    
    # VWAP+L2同向信号
    if pct < -1 and rate >= 0.6:
        return '先买后卖(低估+大单偏买)'
    elif pct > 1 and rate <= 0.4:
        return '先卖后买(高估+大单偏卖)'
    elif pct < -1 and rate < 0.5:
        return '观望(便宜但大单偏卖,可能是诱空)'
    elif pct > 1 and rate > 0.5:
        return '观望(偏贵但大单偏买,可能续涨)'
    else:
        return '不做T(信号不一致)'


if __name__ == '__main__':
    # 测试
    import tushare as ts, os
    pro = ts.pro_api(os.getenv('TUSHARE_TOKEN'))
    df = pro.query('rt_k', ts_code='601899.SH')
    cp = float(df.iloc[0]['close'])
    print('价格:', cp)
    print('VWAP:', calc_vwap('601899', cp))
    print('大单:', calc_big_order_sync('601899'))
    print('振幅:', calc_amplitude('601899'))
    print('打包:', pack_intraday_data('601899', cp))
