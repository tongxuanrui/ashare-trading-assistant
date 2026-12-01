"""余额追踪: 每日对比→记录昨日消耗"""
import requests, os, sqlite3
from datetime import datetime

from core.database import DB_PATH
DS_KEY = os.getenv('DEEPSEEK_API_KEY','')
KIMI_KEY = os.getenv('KIMI_API_KEY','')

def init_balance_table():
    c = sqlite3.connect(str(DB_PATH))
    cur = c.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS api_balance_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            check_time TEXT,
            ds_balance REAL,
            kimi_balance REAL,
            ds_spent REAL,
            kimi_spent REAL,
            note TEXT
        )
    """)
    c.commit()
    c.close()

def query_balances() -> dict:
    """实时查余额"""
    ds = requests.get('https://api.deepseek.com/user/balance',
        headers={'Authorization':'Bearer '+DS_KEY}, timeout=10).json()
    ds_bal = float(ds.get('balance_infos',[{}])[0].get('total_balance',0))
    
    kimi = requests.get('https://api.moonshot.cn/v1/users/me/balance',
        headers={'Authorization':'Bearer '+KIMI_KEY}, timeout=10).json()
    kimi_bal = float(kimi.get('data',{}).get('available_balance',0))
    
    return {'ds': ds_bal, 'kimi': kimi_bal, 'time': datetime.now().isoformat()}

def daily_balance_check() -> dict:
    """每日检查: 对比昨日余额计算消耗"""
    init_balance_table()
    
    today = query_balances()
    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.cursor()
    
    # 查上次记录
    cur.execute("SELECT ds_balance,kimi_balance FROM api_balance_log ORDER BY id DESC LIMIT 1")
    last = cur.fetchone()
    
    if last:
        ds_spent = round(last[0] - today['ds'], 2)
        kimi_spent = round(last[1] - today['kimi'], 2)
    else:
        ds_spent = kimi_spent = 0
    
    # 入库
    cur.execute("INSERT INTO api_balance_log (check_time,ds_balance,kimi_balance,ds_spent,kimi_spent) VALUES (?,?,?,?,?)",
        (today['time'], today['ds'], today['kimi'], ds_spent, kimi_spent))
    conn.commit()
    conn.close()
    
    return {
        'ds': today['ds'], 'kimi': today['kimi'],
        'ds_spent': ds_spent, 'kimi_spent': kimi_spent
    }

def push_balance_report():
    """推送余额到飞书 — 使用feishu_bot统一通道"""
    from core.feishu_bot import send_text_message
    
    r = daily_balance_check()
    ds = r.get('ds', 0)
    ds_spent = r.get('ds_spent', 0)
    kimi = r.get('kimi', 0)
    kimi_spent = r.get('kimi_spent', 0)
    
    msg = (
        f"[balance] {datetime.now().strftime('%m-%d')}\n"
        f"DeepSeek: {ds:.1f}元 | Kimi: {kimi:.1f}元"
    )
    
    if ds < 50:
        msg += f"\n[告警] DeepSeek余额不足50元!"
    if kimi < 20:
        msg += f"\n[告警] Kimi余额不足20元!"
    
    return send_text_message(msg)
