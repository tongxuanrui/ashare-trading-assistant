# -*- coding: utf-8 -*-
"""
L2数据统一服务层 v1.1
数据源分层: 今日→本地MQTT, 历史→ClickHouse
创建: 2026-06-02 | 更新: 新增本地MQTT支持
"""
from datetime import datetime
import os
from typing import Dict, List
from core.ch_query_gateway import QueryPolicy, create_readonly_client
from core.l2_pg import connect_compat
from core.l2_query import ch_security_id

CH_HOST = os.getenv('CLICKHOUSE_HOST', os.getenv('CH_HOST', 'localhost'))
CH_PORT = int(os.getenv('CLICKHOUSE_NATIVE_PORT', os.getenv('CH_PORT', '9000')))
CH_USER = os.getenv('CLICKHOUSE_USER', os.getenv('CH_USER', 'hisdata127'))
CH_PASS = os.getenv('CLICKHOUSE_PASSWORD', os.getenv('CH_PASSWORD', ''))
CH_DB = os.getenv('CLICKHOUSE_DB', os.getenv('CH_DB', 'share'))
DB_PATH = './data/openclaw.db'


def _ch():
    return create_readonly_client(
        QueryPolicy(batch_size=20, max_execution_time=45, max_result_rows=100000)
    )


def _bare(code: str) -> str:
    return code.replace('.SH','').replace('.SZ','').replace('.XSHE','').replace('.XSHG','')


# ========== ClickHouse 历史数据 ==========

def get_trans_summary(code: str, date: str) -> Dict:
    """逐笔成交单日汇总 (ClickHouse) - 深市trans 沪市ngts_tick"""
    bare = _bare(code)
    ch = _ch()
    # 沪市(6开头)→ngts_tick用Price*Volume, 深市→trans用TradePrice*TradeVolume
    if bare.startswith('6'):
        tbl='ngts_tick';col='Price*Volume'
    else:
        tbl='trans';col='TradePrice*TradeVolume'
    try:
        r = ch.execute(
            f"SELECT count() as total, countIf(BuyNo>SellNo) as buy_cnt, countIf(BuyNo<SellNo) as sell_cnt, "
            f"sumIf({col}, BuyNo>SellNo) as buy_amt, sumIf({col}, BuyNo<SellNo) as sell_amt, "
            f"sumIf({col}, BuyNo>SellNo AND {col}<100000) as small_buy, "
            f"sumIf({col}, BuyNo<SellNo AND {col}<100000) as small_sell, "
            f"sumIf({col}, BuyNo>SellNo AND {col}>=100000 AND {col}<300000) as medium_buy, "
            f"sumIf({col}, BuyNo<SellNo AND {col}>=100000 AND {col}<300000) as medium_sell, "
            f"sumIf({col}, BuyNo>SellNo AND {col}>=300000 AND {col}<1000000) as big_buy, "
            f"sumIf({col}, BuyNo<SellNo AND {col}>=300000 AND {col}<1000000) as big_sell, "
            f"sumIf({col}, BuyNo>SellNo AND {col}>=1000000) as super_buy, "
            f"sumIf({col}, BuyNo<SellNo AND {col}>=1000000) as super_sell "
            f"FROM {tbl} WHERE SecurityID=%(code)s AND TradeDate=%(date)s",
            {'code': bare, 'date': date}
        )
        if r and r[0][0] and r[0][0] > 0:
            t = r[0]
            ba, sa = float(t[3] or 0), float(t[4] or 0)
            small_b, small_s = float(t[5] or 0), float(t[6] or 0)
            medium_b, medium_s = float(t[7] or 0), float(t[8] or 0)
            large_b, large_s = float(t[9] or 0), float(t[10] or 0)
            super_b, super_s = float(t[11] or 0), float(t[12] or 0)
            bb, sb = large_b + super_b, large_s + super_s
            return {'total': int(t[0]), 'buy_cnt': int(t[1]), 'sell_cnt': int(t[2]),
                    'buy_amt': ba, 'sell_amt': sa, 'net_amt': ba - sa,
                    'bs_ratio': round(int(t[1])/max(1,int(t[2])), 2),
                    'buy_pct': round(int(t[1])/max(1,int(t[1])+int(t[2])), 4),
                    'big_buy_amt': bb, 'big_sell_amt': sb, 'big_net_amt': bb - sb,
                    'small_buy_amt': small_b, 'small_sell_amt': small_s,
                    'medium_buy_amt': medium_b, 'medium_sell_amt': medium_s,
                    'large_buy_amt': large_b, 'large_sell_amt': large_s,
                    'super_buy_amt': super_b, 'super_sell_amt': super_s,
                    'big_buy_pct': round(bb/max(1,bb+sb), 4),
                    'window_scope': 'full_session_cumulative',
                    'source': 'ClickHouse'}
    finally:
        ch.disconnect()
    return {}


def get_trans_multi_day(code: str, days: int = 6) -> List[Dict]:
    """逐笔成交多日汇总"""
    bare = _bare(code)
    ch = _ch()
    tbl = 'ngts_tick' if bare.startswith('6') else 'trans'
    try:
        dates = sorted([str(d[0]) for d in ch.execute(
            f"SELECT DISTINCT TradeDate FROM {tbl} WHERE SecurityID=%(code)s ORDER BY TradeDate DESC LIMIT 20",
            {'code': bare}
        )])[-days:]
        return [{'date': td, **d} for td in dates if (d := get_trans_summary(code, td))]
    finally:
        ch.disconnect()


# ========== 本地MQTT 今日实时 ==========

def get_local_trans_today(code: str) -> Dict:
    """今日本地MQTT逐笔成交, bs_flag可直接用"""
    bare = _bare(code)
    today = datetime.now().strftime('%Y-%m-%d')
    db = connect_compat()
    try:
        r = db.execute("""
            SELECT COUNT(*) as total,
                   SUM(CASE WHEN bs_flag='B' THEN 1 ELSE 0 END) as buy_cnt,
                   SUM(CASE WHEN bs_flag='S' THEN 1 ELSE 0 END) as sell_cnt,
                   SUM(CASE WHEN bs_flag='B' THEN trade_price*trade_volume ELSE 0 END) as buy_amt,
                   SUM(CASE WHEN bs_flag='S' THEN trade_price*trade_volume ELSE 0 END) as sell_amt,
                   SUM(CASE WHEN bs_flag='B' AND trade_price*trade_volume>=300000 THEN trade_price*trade_volume ELSE 0 END) as big_buy,
                   SUM(CASE WHEN bs_flag='S' AND trade_price*trade_volume>=300000 THEN trade_price*trade_volume ELSE 0 END) as big_sell,
                   SUM(CASE WHEN bs_flag='B' AND trade_price*trade_volume<100000 THEN trade_price*trade_volume ELSE 0 END) as small_buy,
                   SUM(CASE WHEN bs_flag='S' AND trade_price*trade_volume<100000 THEN trade_price*trade_volume ELSE 0 END) as small_sell,
                   SUM(CASE WHEN bs_flag='B' AND trade_price*trade_volume>=100000 AND trade_price*trade_volume<300000 THEN trade_price*trade_volume ELSE 0 END) as medium_buy,
                   SUM(CASE WHEN bs_flag='S' AND trade_price*trade_volume>=100000 AND trade_price*trade_volume<300000 THEN trade_price*trade_volume ELSE 0 END) as medium_sell,
                   SUM(CASE WHEN bs_flag='B' AND trade_price*trade_volume>=300000 AND trade_price*trade_volume<1000000 THEN trade_price*trade_volume ELSE 0 END) as large_buy,
                   SUM(CASE WHEN bs_flag='S' AND trade_price*trade_volume>=300000 AND trade_price*trade_volume<1000000 THEN trade_price*trade_volume ELSE 0 END) as large_sell,
                   SUM(CASE WHEN bs_flag='B' AND trade_price*trade_volume>=1000000 THEN trade_price*trade_volume ELSE 0 END) as super_buy,
                   SUM(CASE WHEN bs_flag='S' AND trade_price*trade_volume>=1000000 THEN trade_price*trade_volume ELSE 0 END) as super_sell
            FROM l2_trans WHERE code=? AND trade_date=?
        """, (bare, today)).fetchone()
        if r and r['total']:
            ba, sa = r['buy_amt'] or 0, r['sell_amt'] or 0
            bb, sb = r['big_buy'] or 0, r['big_sell'] or 0
            return {'total': r['total'], 'buy_cnt': r['buy_cnt'], 'sell_cnt': r['sell_cnt'],
                    'buy_amt': ba, 'sell_amt': sa, 'net_amt': ba - sa,
                    'bs_ratio': round(r['buy_cnt']/max(1,r['sell_cnt']), 2),
                    'buy_pct': round(r['buy_cnt']/max(1,r['buy_cnt']+r['sell_cnt']), 4),
                    'big_buy_amt': bb, 'big_sell_amt': sb, 'big_net_amt': bb - sb,
                    'small_buy_amt': r['small_buy'] or 0,
                    'small_sell_amt': r['small_sell'] or 0,
                    'medium_buy_amt': r['medium_buy'] or 0,
                    'medium_sell_amt': r['medium_sell'] or 0,
                    'large_buy_amt': r['large_buy'] or 0,
                    'large_sell_amt': r['large_sell'] or 0,
                    'super_buy_amt': r['super_buy'] or 0,
                    'super_sell_amt': r['super_sell'] or 0,
                    'big_buy_pct': round(bb/max(1,bb+sb), 4),
                    'window_scope': 'full_session_cumulative',
                    'source': 'MQTT_today'}
    finally:
        db.close()
    return {}


def get_local_order_today(code: str) -> Dict:
    """今日本地MQTT委托+拆单检测"""
    bare = _bare(code)
    today = datetime.now().strftime('%Y-%m-%d')
    db = connect_compat()
    try:
        r = db.execute("""
            SELECT COUNT(*) as total,
                   SUM(CASE WHEN bs_flag='B' THEN 1 ELSE 0 END) as buy_cnt,
                   SUM(CASE WHEN bs_flag='S' THEN 1 ELSE 0 END) as sell_cnt
            FROM l2_order WHERE code=? AND trade_date=?
        """, (bare, today)).fetchone()
        if not r or not r['total']:
            return {}
        result = {'total': r['total'], 'buy_cnt': r['buy_cnt'], 'sell_cnt': r['sell_cnt'],
                  'buy_ratio': round(r['buy_cnt']/max(1,r['total']), 2),
                  'spoof_score': 0, 'spoof_detail': '', 'source': 'MQTT_today'}
        sr = db.execute("""
            SELECT channel, COUNT(*) as cnt,
                   SUM(CASE WHEN bs_flag='B' THEN order_volume ELSE 0 END) as bv,
                   SUM(CASE WHEN bs_flag='S' THEN order_volume ELSE 0 END) as sv
            FROM l2_order WHERE code=? AND trade_date=?
            GROUP BY channel HAVING COUNT(*)>=10 AND (
                SUM(CASE WHEN bs_flag='B' THEN order_volume ELSE 0 END)=0 OR
                SUM(CASE WHEN bs_flag='S' THEN order_volume ELSE 0 END)=0)
            ORDER BY cnt DESC LIMIT 3
        """, (bare, today)).fetchall()
        if sr:
            sc = sum(r['cnt'] for r in sr)
            result['spoof_score'] = min(10, sc//50)
            if result['spoof_score'] >= 5:
                result['spoof_detail'] = f'拆单嫌疑! {len(sr)}通道单向>20笔'
        return result
    finally:
        db.close()


# ========== 统一入口 (自动选源) ==========

def get_flow_summary(code: str, date: str) -> Dict:
    """资金流向分层: 散户[1]中户[2]大户[3]特大户[4]"""
    bare = _bare(code)
    ch = _ch()
    try:
        r = ch.execute(
            "SELECT BuyTurnover[1],BuyTurnover[2],BuyTurnover[3],BuyTurnover[4],"
            "SellTurnover[1],SellTurnover[2],SellTurnover[3],SellTurnover[4] "
            "FROM flow WHERE SecurityID=%(code)s AND TradeDate=toDate(%(date)s) "
            "ORDER BY TradeTime DESC LIMIT 1",
            {'code': ch_security_id(bare), 'date': date}
        )
        if r and r[0][0] is not None:
            t = r[0]
            b = [float(t[i] or 0) for i in range(4)]
            s = [float(t[i] or 0) for i in range(4, 8)]
            inst_net = b[3] - s[3]
            return {
                'retail_net': b[0]-s[0], 'mid_net': b[1]-s[1],
                'big_net': b[2]-s[2], 'inst_net': inst_net,
                'total_net': sum(b)-sum(s),
                'main_force_net': inst_net,
                'main_force_label': '主力流入' if inst_net>1000 else ('主力流出' if inst_net<-1000 else '平衡'),
            }
    finally:
        ch.disconnect()
    return {}


def _default_date() -> str:
    """默认日期: 交易日=今天, 非交易日=最近交易日"""
    today = datetime.now().strftime('%Y-%m-%d')
    try:
        from core.trading_day_checker import is_trading_day, get_prev_trading_day
        if is_trading_day(today.replace('-','')):
            return today  # 交易日 → 用今天(走MQTT实时)
        # 非交易日 → 取最近交易日(走CH历史)
        latest = get_prev_trading_day()
        return f'{latest[:4]}-{latest[4:6]}-{latest[6:8]}' if latest else today
    except:
        return today


def get_trans(code: str, date: str = None) -> Dict:
    """自动选源: 今日→MQTT, 历史→ClickHouse
    默认日期: 交易日=今天, 非交易日=最近交易日"""
    if date is None:
        date = _default_date()
    today = datetime.now().strftime('%Y-%m-%d')
    if date == today:
        local = get_local_trans_today(code)
        if local: return local
    return get_trans_summary(code, date)


def get_full_l2_report(code: str, date: str = None) -> Dict:
    """全维度L2报告, 自动降级"""
    if date is None:
        date = _default_date()
    report = {'code': code, 'date': date, 'source': 'ClickHouse',
              'trans': {}, 'order': {}, 'warnings': []}
    
    report['trans'] = get_trans(code, date)
    
    if date != datetime.now().strftime('%Y-%m-%d'):
        # 历史order从ClickHouse
        try:
            bare = _bare(code)
            ch = _ch()
            r = ch.execute(f"SELECT count() as total, countIf(Side=1) as buy_cnt, countIf(Side=2) as sell_cnt FROM `order` WHERE SecurityID='{bare}' AND TradeDate=toDate('{date}')")
            if r and r[0][0]:
                t = r[0]
                report['order'] = {'total': int(t[0]), 'buy_cnt': int(t[1]), 'sell_cnt': int(t[2]), 'buy_ratio': round(int(t[1])/max(1,int(t[0])),2), 'source': 'ClickHouse'}
            ch.disconnect()
        except:
            pass
    else:
        report['order'] = get_local_order_today(code)
    
    t = report['trans']
    o = report['order']
    if t:
        net = t.get('net_amt', 0); bnet = t.get('big_net_amt', 0)
        if net < -5000 and bnet < -2000: report['warnings'].append('双流出!')
        elif net < 0 and bnet > 1000: report['warnings'].append('洗盘(散卖大买)')
        elif net > 5000 and bnet > 2000: report['warnings'].append('共振买入!')
    if o and o.get('spoof_score', 0) >= 5:
        report['warnings'].append(f'拆单{o["spoof_score"]}/10')
    return report


def l2_quick_str(code: str, date: str = None) -> str:
    """L2一行摘要"""
    r = get_full_l2_report(code, date)
    t = r.get('trans', {})
    if not t: return f"[{code}] L2:无"
    net = t.get('net_amt', 0); big = t.get('big_net_amt', 0)
    bs = t.get('bs_ratio', 0); src = t.get('source', '?')
    w = '; '.join(r['warnings']) if r['warnings'] else ''
    return f"[{code}] 净{net/1e4:+.0f}万 BS={bs:.2f} 大单{big/1e4:+.0f}万 [{src}] {w}"


if __name__ == '__main__':
    print("=== ClickHouse历史 ===")
    print(l2_quick_str('002747', '2026-06-01'))
    print(l2_quick_str('300170', '2026-06-01'))
    print("\n=== 本地MQTT今日 ===")
    print(l2_quick_str('002747'))
    print(l2_quick_str('300170'))
