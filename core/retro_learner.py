"""每日收盘回退学习 — 自动分析今日涨跌是否昨天可预判"""
import sys, os, sqlite3
sys.path.insert(0, '.')
from core.k26_engine import K26Analyzer
from core.realtime_api import get_price_now
from core.config_center import WEBHOOK
from core.notification_gateway import enqueue_webhook
from core.l2_pg import fetchall
from core.business_store import active_watchlist_pairs

CODES = None  # 从配置动态读取

def _get_codes():
    from core.mqtt_config import get_default_stocks
    return get_default_stocks()


def run_retro_analysis():
    """分析今日波动>3%的股票是否昨天可预判"""
    codes=_get_codes()
    movers=[]
    for code in codes:
        p=get_price_now(code)
        if p and abs(p['change'])>3:
            movers.append((code,p['change']))
    
    if not movers:
        return {'highs':0,'lows':0,'predicted':0,'total':0}
    
    results=[]
    c=sqlite3.connect(str(DB_PATH))
    cur=c.cursor()
    
    for code, chg in movers:
        try:
            a = K26Analyzer(code)
            if not a.k10 or len(a.k10)<5:continue
            # 3 signals: MA粘合, 窄幅横盘, L2蓄力
            ma_sticky = abs(a.ma5 - a.ma20) / a.ma20 < 0.02 if a.ma20 > 0 else False
            
            recent5 = a.k10[-5:]
            rng = (max(k['high'] for k in recent5) - min(k['low'] for k in recent5)) / min(k['low'] for k in recent5) * 100
            tight_range = rng < 8
            
            l2_rows = fetchall("""SELECT SUM(buy_turnover_0+buy_turnover_1-sell_turnover_0-sell_turnover_1)/1000000 as net
                FROM l2_flow WHERE code=%s GROUP BY trade_date ORDER BY trade_date DESC LIMIT 3""", (code,))
            l2_acc = sum(1 for r2 in l2_rows if r2[0] and r2[0] > 0) >= 2
            
            signals = sum([ma_sticky, tight_range, l2_acc])
            predictable = signals >= 2
            direction = 'up' if chg > 0 else 'down'
            
            results.append({
                'code': code, 'chg': chg, 'direction': direction,
                'signals': signals, 'predictable': predictable,
                'ma_sticky': ma_sticky, 'tight_range': tight_range,
                'l2_acc': l2_acc
            })
        except Exception as e:
            continue
    
    c.close()
    
    # Stats
    total=len(results)
    predicted=sum(1 for r in results if r['predictable'])
    up_count=sum(1 for r in results if r['direction']=='up')
    
    # 入库
    import datetime
    c2=sqlite3.connect(str(DB_PATH))
    today=datetime.date.today().isoformat()
    c2.execute('''CREATE TABLE IF NOT EXISTS retro_analysis (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        analysis_date TEXT, code TEXT, chg REAL, direction TEXT,
        signals INTEGER, predictable INTEGER,
        ma_sticky INTEGER, tight_range INTEGER, l2_acc INTEGER,
        created_at TEXT DEFAULT(datetime(\'now\',\'localtime\'))
    )''')
    for r in results:
        c2.execute('INSERT INTO retro_analysis(analysis_date,code,chg,direction,signals,predictable,ma_sticky,tight_range,l2_acc) VALUES(?,?,?,?,?,?,?,?,?)',(
            today,r['code'],r['chg'],r['direction'],r['signals'],
            int(r['predictable']),int(r['ma_sticky']),int(r['tight_range']),int(r['l2_acc'])))
    c2.commit();c2.close()
    
    # Push飞书
    import requests
    # 获取股票名
    names=dict(active_watchlist_pairs())
    
    lines=['**昨日波动>3%%: %d只** (涨%d / 跌%d)'%(total,up_count,total-up_count)]
    lines.append('**可预判: %d/%d (%.0f%%)**'%(predicted,total,predicted/total*100 if total>0 else 0))
    lines.append('')
    for r in sorted(results,key=lambda x:-abs(x['chg'])):
        name=names.get(r['code'],r['code'])
        icon='Y' if r['predictable'] else 'N'
        lines.append('%s %s %s %+.1f%% [%d/3] MA:%s Range:%s L2:%s'%(
            icon,r['code'],name,r['chg'],r['signals'],
            'Y' if r['ma_sticky'] else 'N',
            'Y' if r['tight_range'] else 'N',
            'Y' if r['l2_acc'] else 'N'))
    
    card={'msg_type':'interactive','card':{
        'header':{'title':{'tag':'plain_text','content':'收盘回退学习'},'template':'blue'},
        'elements':[
            {'tag':'div','text':{'tag':'lark_md','content':'\n'.join(lines)}},
            {'tag':'note','elements':[{'tag':'plain_text','content':'每日自动 | 已入库'}]}
        ]
    }}
    enqueue_webhook(WEBHOOK,json=card,source=__name__)
    return {'highs':up_count,'lows':total-up_count,'predicted':predicted,'total':total}

if __name__ == '__main__':
    ok = run_retro_analysis()
    print('Retro analysis: ' + ('OK' if ok else 'No movers or push failed'))
