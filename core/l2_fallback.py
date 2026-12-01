"""L2数据回退层: 本地缺数据时自动走ClickHouse"""
import clickhouse_connect
from core.l2_pg import fetchone
from datetime import datetime

from core.database import DB_PATH
from core.l2_query import ch_security_id
CH_HOST = 'localhost'
CH_PORT = 8123
CH_USER = 'hisdata127'
CH_PASS = 'his@B7V6'
CH_DB = 'share'

def get_l2_from_ch(code: str, days_back: int = 3) -> dict:
    """从ClickHouse获取最近N天的L2数据汇总"""
    ch = clickhouse_connect.get_client(host=CH_HOST, port=CH_PORT,
        username=CH_USER, password=CH_PASS, database=CH_DB)
    
    result = {'source': 'clickhouse', 'days': [], 'summary': {}}
    
    # 确定交易所
    is_sh = code.startswith('6')
    sid_flow = ch_security_id(code)
    
    # 从flow表获取最近5天资金流
    try:
        r = ch.query("""
            SELECT TradeDate, 
                   arraySum(BuyTurnover) / 10000,
                   arraySum(SellTurnover) / 10000
            FROM flow WHERE SecurityID='%s' 
            ORDER BY TradeDate DESC LIMIT %d""" % (sid_flow, days_back))
        
        total_buy = total_sell = 0
        for row in r.result_rows:
            buy = float(row[1] or 0)
            sell = float(row[2] or 0)
            total_buy += buy
            total_sell += sell
            result['days'].append({
                'date': str(row[0]),
                'buy_w': round(buy, 0),
                'sell_w': round(sell, 0),
                'net_w': round(buy - sell, 0)
            })
        
        o_ratio = total_buy / max(total_sell, 1)
        
        # 综合评分
        score = 0
        if o_ratio > 1.5: score += 3
        elif o_ratio > 1.1: score += 2
        elif o_ratio > 1.0: score += 1
        if total_buy - total_sell > 10000: score += 1
        
        if score >= 4: label = 'mild_buy'
        elif score >= 2: label = 'mild_buy'
        elif score >= 0: label = 'neutral'
        else: label = 'mild_sell'
        
        result['summary'] = {
            'order_total': 0,
            'buy_ratio': round(o_ratio, 2),
            'net_w': round(total_buy - total_sell, 0),
            'pressure_score': score,
            'pressure_label': label,
            'source_label': 'CH历史(%dd)' % days_back
        }
    except Exception as e:
        result['error'] = str(e)[:80]
    
    ch.close()
    return result


def get_l2_hybrid(code: str) -> dict:
    """混合L2获取: 优先本地,缺则走ClickHouse"""
    today = datetime.now().strftime('%Y-%m-%d')
    
    # 1. 检查本地
    local_count = fetchone(
        "SELECT COUNT(*) FROM l2_order WHERE code=%s AND trade_date=%s",
        (code, today),
    )[0]
    
    if local_count > 1000:
        # 本地有数据,直接返回标签
        return {'source': 'local', 'rows': local_count, 'label': ''}
    
    # 2. 本地缺数据,走ClickHouse
    ch_data = get_l2_from_ch(code, days_back=5)
    return {
        'source': 'clickhouse_fallback',
        'local_rows': local_count,
        'ch_data': ch_data
    }


def l2_fallback_summary_str(code: str) -> str:
    """给K2.6用的L2回退摘要(本地缺数据时)"""
    hybrid = get_l2_hybrid(code)
    
    if hybrid['source'] == 'local':
        return ''  # 本地有数据,不用回退
    
    ch = hybrid.get('ch_data', {})
    s = ch.get('summary', {})
    if not s:
        return '[L2: 无本地数据,ClickHouse也未查到]'
    
    days_info = ', '.join(
        '%s:%+.0fw' % (d['date'][-5:], d['net_w'])
        for d in ch.get('days', [])[:3]
    )
    
    return '[!今日无实时L2(未订阅MQTT)]\n[L2回退-%s] 近%d日净%+.0fw 比%.2f %s(%d分) | %s' % (
        s.get('source_label', 'CH'),
        len(ch.get('days', [])),
        s.get('net_w', 0),
        s.get('buy_ratio', 0),
        s.get('pressure_label', '?'),
        s.get('pressure_score', 0),
        days_info
    )


if __name__ == '__main__':
    # 测试: 新加入的股票(本地无L2)
    for code in ['002487', '300442', '002015', '000815']:
        r = get_l2_hybrid(code)
        print('%s: source=%s local=%d' % (code, r['source'], r.get('local_rows', 0)))
        if r['source'] == 'clickhouse_fallback':
            print('  summary:', r['ch_data'].get('summary', {}))
    
    print()
    # 测试: 已有数据的股票
    for code in ['600206', '601899']:
        r = get_l2_hybrid(code)
        print('%s: source=%s rows=%d' % (code, r['source'], r.get('rows', 0)))
    
    print()
    print('=== K2.6 format ===')
    for code in ['300442', '002015']:
        print(l2_fallback_summary_str(code))
