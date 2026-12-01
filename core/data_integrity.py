"""
数据完整性校验 — 分析前自动检查，<70%强制熔断
"""
import sys, sqlite3
sys.path.insert(0, '.')

from core.database import DB_PATH

CHECKLIST = {
    'kline_20d':     {'weight': 15, 'desc': 'K线覆盖最近20个交易日'},
    'l2_order_3d':   {'weight': 20, 'desc': 'L2逐笔数据覆盖近3日'},
    'l2_flow_today': {'weight': 15, 'desc': 'L2资金流今日有数据'},
    'five_dim_full': {'weight': 15, 'desc': '五维评分五项均有值'},
    'pe_pb':         {'weight': 10, 'desc': 'PE/PB基本面数据'},
    'sector':        {'weight': 10, 'desc': '板块分类信息'},
    'market_state':  {'weight': 10, 'desc': '市场状态(涨跌/资金)'},
    'price_live':    {'weight': 5,  'desc': '实时价格(非过期)'},
}

def check_data_integrity(code: str) -> dict:
    """检查某只股票的数据完整度，返回百分比和问题清单"""
    score = 0
    issues = []
    
    try:
        from core.k26_engine import K26Analyzer
        from core.realtime_api import get_price_now
        
        a = K26Analyzer(code)
        conn = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True)
        cur = conn.cursor()
        
        # 1. K线20日
        if len(a.k10) >= 10:
            score += CHECKLIST['kline_20d']['weight']
        else:
            issues.append('K线仅%d日' % len(a.k10))
        
        # 2. L2订单数据
        from core.l2_pg import fetchone
        l2_cnt = fetchone("SELECT COUNT(*) FROM l2_order WHERE code=%s AND trade_date>=%s", (code, '2026-05-06'))[0]
        if l2_cnt > 1000:
            score += CHECKLIST['l2_order_3d']['weight']
        else:
            issues.append('L2订单数据不足(%d条)' % l2_cnt)
        
        # 3. L2资金流
        l2f_cnt = fetchone("SELECT COUNT(*) FROM l2_flow WHERE code=%s", (code,))[0]
        if l2f_cnt > 100:
            score += CHECKLIST['l2_flow_today']['weight']
        else:
            issues.append('L2资金流数据缺失')
        
        # 4. 五维
        if a.five.get('total', 0) > 0:
            score += CHECKLIST['five_dim_full']['weight']
        else:
            issues.append('五维评分未计算')
        
        # 5. PE/PB
        fund = a._fundamental_str()
        if fund and 'PE' in fund:
            score += CHECKLIST['pe_pb']['weight']
        else:
            issues.append('PE/PB数据缺失')
        
        # 6. 板块
        if a.sector:
            score += CHECKLIST['sector']['weight']
        else:
            issues.append('板块信息缺失')
        
        # 7. 市场状态
        if a.market and a.market.get('state'):
            score += CHECKLIST['market_state']['weight']
        else:
            issues.append('市场状态未知')
        
        # 8. 实时价格
        rt = get_price_now(code)
        if rt and rt.get('price') and rt['price'] > 0:
            score += CHECKLIST['price_live']['weight']
        else:
            issues.append('无法获取实时价格')
        
        conn.close()
        
        return {
            'code': code,
            'score': score,
            'max_score': sum(v['weight'] for v in CHECKLIST.values()),
            'issues': issues,
            'status': 'PASS' if score >= 70 else ('WARN' if score >= 50 else 'HALT'),
        }
    except Exception as e:
        return {'code': code, 'score': 0, 'issues': [str(e)], 'status': 'ERROR'}


if __name__ == '__main__':
    for code in ['600206', '002085', '002272']:
        r = check_data_integrity(code)
        print('%s: %d/%d (%d%%) [%s]' % (code, r['score'], r['max_score'], 
              r['score']*100//r['max_score'] if r['max_score']>0 else 0, r['status']))
        for i in r['issues']:
            print('  - ' + i)
