"""板块共振下跌预警 — 心跳监控用"""
import sqlite3, tushare as ts, requests
from datetime import datetime
from core.notification_gateway import enqueue_webhook
from core.business_store import sectors_for_stock

WEBHOOK = None

def check_sector_panic() -> dict:
    """检查板块共振下跌: 同板块3只以上跌幅>2% → 告警"""
    db = sqlite3.connect('./data/openclaw.db')
    pro = ts.pro_api()
    
    # 尖子班所有股票 → 按板块分组
    from core.mqtt_config import get_subscription_snapshot
    codes = list(get_subscription_snapshot().stocks)
    
    # 板块映射
    sector_map = {}
    for code in codes:
        for s in sectors_for_stock(code):
            if s not in sector_map: sector_map[s] = []
            sector_map[s].append(code)
    
    alerts = []
    
    for sector, stocks in sector_map.items():
        if len(stocks) < 3:  # 至少3只才有共振意义
            continue
        
        down_stocks = []
        for code in stocks:
            try:
                suffix = '.SH' if code.startswith('6') else '.SZ'
                rt = pro.query('rt_k', ts_code=code+suffix)
                if rt is None or len(rt) == 0: continue
                r = rt.iloc[0]
                chg = (float(r['close'])/float(r['pre_close'])-1)*100
                if chg <= -2:  # 跌幅>2%
                    down_stocks.append(f"{code}({chg:+.1f}%)")
            except:
                pass
        
        if len(down_stocks) >= 3:
            alerts.append({
                'sector': sector,
                'count': len(down_stocks),
                'stocks': down_stocks,
                'message': f"🚨 [{sector}] 板块共振下跌! {len(down_stocks)}只跌幅>2%: {', '.join(down_stocks[:5])}"
            })
    
    db.close()
    return {'alerts': alerts, 'count': len(alerts)}


def push_sector_alerts():
    """检查并推送板块共振下跌告警"""
    result = check_sector_panic()
    if result['count'] == 0:
        return {'pushed': False, 'message': '无板块共振下跌'}
    
    for a in result['alerts']:
        enqueue_webhook(WEBHOOK, json={
            'msg_type': 'text',
            'content': {'text': a['message'] + '\n⚠️ 建议:检查持仓+考虑止损+不开新仓'}
        }, timeout=10)
    
    return {'pushed': True, 'alerts': result['alerts']}


if __name__ == '__main__':
    r = push_sector_alerts()
    print(r)
