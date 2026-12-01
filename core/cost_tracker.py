"""
轻量费用追踪 — 记录每日DeepSeek API消耗
数据来源: session token统计 + 用户手动输入余额
"""

import logging
from datetime import datetime, date
from core.database import get_conn

logger = logging.getLogger('core.cost_tracker')


def ensure_table():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_api_cost (
                date TEXT PRIMARY KEY,
                total_tokens INTEGER,
                input_tokens INTEGER,
                output_tokens INTEGER,
                estimated_cost_usd REAL,
                model TEXT,
                notes TEXT,
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )
        """)
        
        conn.execute("""
            CREATE TABLE IF NOT EXISTS api_balance (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                balance_cny REAL,
                last_topup_date TEXT,
                last_topup_amount REAL,
                updated_at TEXT DEFAULT (datetime('now','localtime'))
            )
        """)
        
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_balance (
                date TEXT,
                model TEXT DEFAULT 'deepseek',
                balance_cny REAL,
                topped_up REAL DEFAULT 0,
                granted REAL DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now','localtime')),
                PRIMARY KEY (date, model)
            )
        """)


def record_daily_cost(input_tokens: int, output_tokens: int, 
                       cost_usd: float = 0, model: str = 'deepseek-v4-pro'):
    """记录当日API消耗"""
    ensure_table()
    today = date.today().isoformat()
    
    with get_conn() as conn:
        # 检查是否已有记录
        row = conn.execute(
            "SELECT total_tokens FROM daily_api_cost WHERE date=?", (today,)
        ).fetchone()
        
        if row:
            conn.execute(
                "UPDATE daily_api_cost SET total_tokens=total_tokens+?, "
                "input_tokens=input_tokens+?, output_tokens=output_tokens+?, "
                "estimated_cost_usd=estimated_cost_usd+? WHERE date=?",
                (input_tokens+output_tokens, input_tokens, output_tokens, cost_usd, today)
            )
        else:
            conn.execute(
                "INSERT INTO daily_api_cost (date, total_tokens, input_tokens, output_tokens, estimated_cost_usd, model) "
                "VALUES (?,?,?,?,?,?)",
                (today, input_tokens+output_tokens, input_tokens, output_tokens, cost_usd, model)
            )


def set_balance(balance_cny: float):
    """设置/更新API余额"""
    ensure_table()
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO api_balance (id, balance_cny, last_topup_date, last_topup_amount) "
            "VALUES (1, ?, date('now'), ?)",
            (balance_cny, balance_cny)
        )



def fetch_balance(provider: str = 'deepseek') -> dict:
    """从 API 自动获取余额，支持多模型"""
    import os, requests, json
    
    configs = {
        'deepseek': {
            'url': 'https://api.deepseek.com/user/balance',
            'key_env': 'DEEPSEEK_API_KEY',
            'balance_path': ['balance_infos', 0, 'total_balance'],
            'topped_up_path': ['balance_infos', 0, 'topped_up_balance'],
            'granted_path': ['balance_infos', 0, 'granted_balance'],
        },
        'kimi': {
            'url': 'https://api.moonshot.cn/v1/users/me/balance',
            'key_env': 'KIMI_API_KEY',
            'balance_path': ['data', 'available_balance'],
            'topped_up_path': ['data', 'cash_balance'],
            'granted_path': ['data', 'voucher_balance'],
        },
    }
    
    cfg = configs.get(provider)
    if not cfg:
        return {"error": f"Unknown provider: {provider}"}
    
    try:
        key = os.getenv(cfg['key_env'])
        if not key:
            return {"error": f"{cfg['key_env']} not set"}
        
        r = requests.get(
            cfg['url'],
            headers={'Authorization': f'Bearer {key}', 'Accept': 'application/json'},
            timeout=10
        )
        if r.status_code != 200:
            return {"error": f"API returned {r.status_code}"}
        
        data = r.json()
        
        # Navigate to balance value
        def get_nested(d, path):
            for p in path:
                if isinstance(d, list):
                    d = d[p]
                elif isinstance(d, dict):
                    d = d.get(p, 0)
                else:
                    return 0
            return float(d or 0)
        
        balance = get_nested(data, cfg['balance_path'])
        topped_up = get_nested(data, cfg['topped_up_path'])
        granted = get_nested(data, cfg['granted_path'])
        
        set_balance(balance)  # 更新总余额
        return {"total": balance, "topped_up": topped_up, "granted": granted}
    except Exception as e:
        return {"error": str(e)}

def get_balance() -> dict:
    """获取余额信息"""
    ensure_table()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM api_balance WHERE id=1").fetchone()
    if not row:
        return {'balance_cny': 0, 'message': '未设置余额'}
    return {'balance_cny': row['balance_cny'], 'last_topup': row['last_topup_date']}


def get_cost_summary(days: int = 7) -> dict:
    """获取费用汇总"""
    ensure_table()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM daily_api_cost ORDER BY date DESC LIMIT ?",
            (days,)
        ).fetchall()
    
    if not rows:
        return {'message': '无费用记录'}
    
    records = [dict(r) for r in rows]
    total_tokens = sum(r['total_tokens'] for r in records)
    total_cost = sum(r['estimated_cost_usd'] or 0 for r in records)
    
    # 今日
    today = date.today().isoformat()
    today_rec = next((r for r in records if r['date'] == today), None)
    
    balance = get_balance()
    
    # 估算剩余天数
    if total_cost > 0 and balance.get('balance_cny'):
        daily_avg_cny = total_cost / len(records) * 7.2  # USD→CNY
        remaining_days = int(balance['balance_cny'] / daily_avg_cny) if daily_avg_cny > 0 else 999
    else:
        remaining_days = None
    
    return {
        'today': {
            'tokens': today_rec['total_tokens'] if today_rec else 0,
            'cost_usd': today_rec['estimated_cost_usd'] if today_rec else 0,
        } if today_rec else None,
        'week': {
            'total_tokens': total_tokens,
            'total_cost_usd': round(total_cost, 4),
            'total_cost_cny': round(total_cost * 7.2, 2),
        },
        'balance': balance,
        'remaining_days': remaining_days,
        'records': records,
    }


def get_cost_text() -> str:
    """生成费用一句话总结（自动拉取真实余额）"""
    # 自动获取所有模型余额
    for provider in ['deepseek', 'kimi']:
        try:
            bal = fetch_balance(provider)
            if 'total' in bal:
                today = date.today().isoformat()
                ensure_table()
                with get_conn() as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO daily_balance (date, model, balance_cny, topped_up, granted) VALUES (?,?,?,?,?)",
                        (today, provider, bal['total'], bal.get('topped_up',0), bal.get('granted',0))
                    )
        except:
            pass
    
    summary = get_cost_summary(days=7)
    
    if 'message' in summary:
        parts = ['暂无费用数据']
    else:
        parts = []
        if summary.get('week'):
            w = summary['week']
            parts.append(f"7日消费: CNY {w['total_cost_cny']:.2f}")
    
    # 今日余额（按模型分别计算昨日消费）
    with get_conn() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS daily_balance (date TEXT, model TEXT DEFAULT 'deepseek', balance_cny REAL, PRIMARY KEY (date, model))")
        rows = conn.execute("SELECT date, model, balance_cny FROM daily_balance ORDER BY date DESC LIMIT 5").fetchall()
        if rows:
            # 按模型分组
            by_model = {}
            for r in rows:
                by_model.setdefault(r['model'], []).append(r)
            
            for model, recs in by_model.items():
                if len(recs) >= 2:
                    daily_cost = recs[1]['balance_cny'] - recs[0]['balance_cny']
                    if daily_cost > 0:
                        label = 'DS' if model == 'deepseek' else model[:6]
                        parts.append(f"{label}昨日: CNY {daily_cost:.2f}")
                parts.append(f"{model}余额: CNY {recs[0]['balance_cny']:.2f}")
    
    return ' | '.join(parts)
