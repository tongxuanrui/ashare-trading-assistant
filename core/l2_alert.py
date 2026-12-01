"""L2紧急信号检测 — 测试版 (飞书推送，短信待阿里云开通后切换)"""
import requests,time,sys,os
sys.path.insert(0,'.')
from core.notification_gateway import enqueue_webhook
from core.l2_pg import fetchone
from core.business_store import watchlist_name

WEBHOOK=None
DB='./data/openclaw.db'

def check_alerts(held_codes=['603993','002896']):
    """检查持仓L2紧急信号"""
    alerts=[]
    for code in held_codes:
        name=watchlist_name(code, code)
        today='2026-07-07'
        total=fetchone("SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=%s",(code,today))[0]
        if total<100: continue
        
        # 全时段L2
        b=fetchone("SELECT sum(trade_volume) FROM l2_trans WHERE code=%s AND trade_date=%s AND buy_no>sell_no",(code,today))[0] or 0
        s=fetchone("SELECT sum(trade_volume) FROM l2_trans WHERE code=%s AND trade_date=%s AND buy_no<sell_no",(code,today))[0] or 0
        bp=b/(b+s)*100 if b+s else 50
        
        # 拆单检测
        from core.split_detector import detect_order_splitting
        split=detect_order_splitting(code,today)
        
        # 连续低L2警告
        min_i=fetchone("SELECT min(id) FROM l2_trans WHERE code=%s AND trade_date=%s",(code,today))[0]
        max_i=fetchone("SELECT max(id) FROM l2_trans WHERE code=%s AND trade_date=%s",(code,today))[0]
        rng=max_i-min_i
        segs=[]
        for q in [25,50,75,100]:
            cut=int(min_i+rng*q/100)
            b2=fetchone("SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND id<=%s AND buy_no>sell_no",(code,today,cut))[0]
            s2=fetchone("SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND id<=%s AND buy_no<sell_no",(code,today,cut))[0]
            segs.append(b2/(b2+s2)*100 if b2+s2 else 50)
        
        # Check rules
        sigs=[]
        if bp<40: sigs.append(f'全时段失血 L2买{bp:.0f}%')
        if split['splitting'] and split['confidence']>=80:
            sigs.append('拆单出货'+str(split['confidence'])+'%')
        if segs[3]<segs[1]-10: sigs.append(f'L2加速下跌 {segs[0]:.0f}→{segs[3]:.0f}%')
        
        if sigs:
            alerts.append(f'{name}({code}):\n  '+'\n  '.join(sigs))
    
    if alerts:
        msg='⚠️ L2紧急信号:\n\n'+'\n\n'.join(alerts)
        r=enqueue_webhook(WEBHOOK,json={'msg_type':'text','content':{'text':msg}},source=__name__)
        print('Alert sent!' if r.status_code==200 else 'Failed: '+str(r.status_code))
        print(msg)
    else:
        print('No alerts')
    return alerts

if __name__=='__main__':
    check_alerts()
