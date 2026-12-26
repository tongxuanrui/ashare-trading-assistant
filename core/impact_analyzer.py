# 产业链冲击分析 — 某板块被砸 哪些股受影响
from contextlib import closing
import os
import sqlite3
import sys

import requests

if __name__ == '__main__':
    sys.path.insert(0, '.')

from core.business_store import active_watchlist_pairs


def impact_analysis(sector, reason='被看空'):
    """某板块被砸 → 池内哪些股受影响"""
    key = os.getenv('REALTIME_NEWS_API_KEY', '').strip()
    if not key:
        return []
    # 1. supply_chain表查该板块上下游
    with closing(sqlite3.connect('./data/openclaw.db', timeout=5)) as db:
        chain = db.execute(
            "SELECT tier,stock_code,stock_name,role FROM supply_chain "
            "WHERE chain_name=? AND is_active=1 ORDER BY tier", (sector,),
        ).fetchall()
    
    # 2. 池内所有股的情绪共振
    pool=active_watchlist_pairs()
    active_codes={code for code,_ in pool}
    affected=[]
    
    for code,name in pool:
        try:
            r=requests.get(f'https://realtime-news.top/api/factor/{code}',
                params={'api_key':key,'realtime':'true'},timeout=3)
            if r.status_code==200:
                f=r.json().get('factors',{})
                resonance=f.get('sector_resonance_30m',0)  # 板块共振强度
                supply=f.get('supply_chain_signal',0)       # 供应链溢出
                sent_30m=f.get('news_sent_30m',0)            # 即时情绪
                
                impact=0
                # 供应链直接关联 → 强影响
                if supply>0.2: impact+=3
                if supply>0: impact+=2
                # 板块共振 → 中等影响
                if resonance>0.5: impact+=2
                elif resonance>0.2: impact+=1
                # 当前情绪已经转负
                if sent_30m<-0.1: impact+=1
                
                if impact>=2:
                    affected.append((impact,code,name,resonance,supply,sent_30m))
        except: pass
    
    affected.sort(key=lambda x:-x[0])
    
    print(f'【{sector} {reason}】→ 池内影响分析\n')
    
    if chain:
        print('供应链直接关联:')
        for tier,code,name,role in chain:
            in_pool=code in active_codes
            tag='在池' if in_pool else ''
            print(f'  T{tier} {code} {name} — {role} {tag}')
    
    print(f'\n情绪因子命中 (板块共振+供应链):')
    if affected:
        for imp,code,name,res,supp,sent in affected:
            tag='🔴' if imp>=4 else '🟠' if imp>=3 else '🟡'
            reasons=[]
            if supp>0: reasons.append(f'供应链{supp:+.2f}')
            if res>0.5: reasons.append(f'共振{res:.2f}')
            if sent<-0.1: reasons.append(f'情绪{sent:+.2f}')
            reason_text = " | ".join(reasons)
            print(f'{tag} {code} {name}: 影响{imp}级 {reason_text}')
    else:
        print('  无池内股受到显著影响')
    
    return affected


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    impact_analysis('通信5G', 'CPO被看空')
    impact_analysis('AI算力', '退潮')
