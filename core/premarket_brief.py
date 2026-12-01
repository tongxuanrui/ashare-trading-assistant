"""盘前简报 — 每天8:55自动推送:隔夜宏观+持仓状态+关键信号"""
import requests, os, sqlite3
from datetime import datetime
from core.notification_gateway import enqueue_webhook

WEBHOOK = None

def get_macro():
    """宏观环境"""
    try:
        r = requests.get(f"https://realtime-news.top/api/factor/macro?api_key={os.environ.get('REALTIME_NEWS_API_KEY','')}", timeout=8)
        items = r.json().get('items', {})
        sse = items.get('SSE', {}).get('pct', 0)
        csi = items.get('CSI300', {}).get('pct', 0)
        sp = items.get('SP500F', {}).get('pct', 0)
        return f"昨收: 上证{sse:+.1f}% 沪深300{csi:+.1f}% 标普期货{sp:+.1f}%"
    except:
        return "宏观数据获取失败"

def get_holdings():
    """持仓状态"""
    from core.l2_pg import fetchall
    buys = fetchall("""
        SELECT code,name,cost_price,quantity
        FROM current_positions WHERE quantity>0 ORDER BY owner,code
    """)
    sell_map = {}
    
    if not buys:
        return "空仓"
    
    lines = []
    for code, name, cost, qty in buys:
        sold = sell_map.get(code, 0)
        if qty <= sold: continue
        hold_qty = qty - sold
        try:
            import tushare as ts
            r = ts.pro_api().query('rt_k', ts_code=code+('.SH' if code.startswith('6') else '.SZ'))
            if r is not None and len(r) > 0:
                price = float(r.iloc[0]['close'])
                pnl = round((price - cost) * hold_qty)
                pnl_pct = round((price/cost - 1) * 100, 1)
                lines.append(f"  {code} {name}: {hold_qty}股@{cost:.1f} 现{price:.1f}({pnl_pct:+.1f}%) 浮{pnl:+d}")
        except:
            lines.append(f"  {code} {name}: {hold_qty}股@{cost:.1f}")
    return '\n'.join(lines) if lines else '空仓'

def get_key_signals():
    """池内关键信号"""
    db = sqlite3.connect('./data/openclaw.db')
    today = datetime.now().strftime('%Y-%m-%d')
    
    signals = []
    # 用昨日l2_daily_summary扫描
    yesterday = (datetime.now().timestamp() - 86400)
    yesterday_str = datetime.fromtimestamp(yesterday).strftime('%Y%m%d')
    
    # 昨日L2最强偏买
    from core.l2_pg import fetchall
    top = fetchall("""
        SELECT code, trans_buy_ratio, trans_total 
        FROM l2_daily_summary WHERE trade_date=%s
        AND trans_buy_ratio > 1.1 AND trans_total > 5000
        ORDER BY trans_buy_ratio DESC LIMIT 3
    """, (datetime.fromtimestamp(yesterday).strftime('%Y-%m-%d'),))
    
    if top:
        items = [f"{c}(B/S={r:.2f})" for c, r, t in top]
        signals.append(f"昨L2偏买: {', '.join(items)}")
    db.close()
    return '\n'.join(signals) if signals else '无特殊信号'

def run_premarket_brief():
    """生成并推送盘前简报"""
    macro = get_macro()
    holdings = get_holdings()
    signals = get_key_signals()
    
    # L2状态
    l2_status = '未知'
    try:
        from core.mqtt_config import get_subscription_snapshot
        from core.l2_pg import fetchone
        mqtt_cnt = len(get_subscription_snapshot().stocks)
        yesterday = __import__('datetime').date.today().isoformat()
        l2_cnt = fetchone("SELECT COUNT(*) FROM l2_trans WHERE trade_date=%s", (yesterday,))[0]
        l2_status = f'MQTT {mqtt_cnt}只订阅 昨日{l2_cnt}条数据流入'
    except:
        pass
    
    msg = f"""**盘前简报** {datetime.now().strftime('%m-%d %H:%M')}

宏观: {macro}

L2: {l2_status}

持仓:
{holdings}

昨日信号:
{signals}

今日关注: 检查MQTT是否启动, 检查持仓止损单是否挂好"""
    
    try:
        enqueue_webhook(WEBHOOK, json={'msg_type': 'text', 'content': {'text': msg}}, source=__name__)
        print("盘前简报已推送")
    except Exception as e:
        print(f"推送失败: {e}")
    return msg

if __name__ == '__main__':
    print(run_premarket_brief())
