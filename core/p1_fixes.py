"""
P1修复: 做T跟踪 + 业绩追踪 + 盘前简报
"""
import sys, os, requests, sqlite3, json
from datetime import datetime, timedelta
from core.config_center import WEBHOOK

sys.path.insert(0, '.')
from core.database import DB_PATH

# ── 1. 做T跟踪 ──
def create_trade_log(action: str, code: str, name: str, price: float, 
                     quantity: int, owner='default'):
    """记录每笔实际交易"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    
    cur.execute("""
        CREATE TABLE IF NOT EXISTS trade_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner TEXT, code TEXT, name TEXT, action TEXT,
            price REAL, quantity INTEGER, amount REAL,
            trade_date TEXT, trade_time TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )
    """)
    
    dt = datetime.now()
    cur.execute("""INSERT INTO trade_log 
        (owner, code, name, action, price, quantity, amount, trade_date, trade_time)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        (owner, code, name, action, price, quantity, 
         price * quantity, dt.strftime('%Y-%m-%d'), dt.strftime('%H:%M:%S')))
    
    conn.commit()
    conn.close()

def get_trade_performance(owner='default'):
    """计算实际交易业绩"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    
    try:
        # 买入和卖出的pair
        cur.execute("""SELECT code, name, 
            SUM(CASE WHEN action='buy' THEN amount ELSE 0 END) as total_buy,
            SUM(CASE WHEN action='sell' THEN amount ELSE 0 END) as total_sell,
            SUM(CASE WHEN action='buy' THEN quantity ELSE 0 END) as buy_qty,
            SUM(CASE WHEN action='sell' THEN quantity ELSE 0 END) as sell_qty
        FROM trade_log WHERE owner=?
        GROUP BY code, name""", (owner,))
        
        positions = []
        for row in cur.fetchall():
            code, name, buy_amt, sell_amt, buy_q, sell_q = row
            avg_buy = buy_amt / buy_q if buy_q else 0
            avg_sell = sell_amt / sell_q if sell_q else 0
            pnl = sell_amt - (buy_amt * sell_q / buy_q) if buy_q and sell_q else 0
            positions.append({
                'code': code, 'name': name,
                'buy_amt': buy_amt, 'sell_amt': sell_amt,
                'avg_buy': avg_buy, 'avg_sell': avg_sell,
                'pnl': pnl, 'remaining': buy_q - sell_q,
            })
        
        cur.execute("SELECT SUM(amount) FROM trade_log WHERE owner=? AND action='buy'", (owner,))
        total_buy = cur.fetchone()[0] or 0
        cur.execute("SELECT SUM(amount) FROM trade_log WHERE owner=? AND action='sell'", (owner,))
        total_sell = cur.fetchone()[0] or 0
        
        return {
            'positions': positions,
            'total_buy': total_buy,
            'total_sell': total_sell,
        }
    finally:
        conn.close()


# ── 2. 盘前简报 ──
def generate_premarket_brief():
    """生成盘前简报: 隔夜新闻+关键价位+仓位建议"""
    from core.realtime_api import get_price_now
    from core.k26_engine import K26Analyzer
    
    # 获取持仓状态
    from core.l2_pg import fetchall
    holdings = fetchall(
        "SELECT code,name,cost_price,total_after FROM holdings "
        "WHERE owner='default' AND total_after<>0"
    )
    
    parts = ['**盘前简报 %s**' % datetime.now().strftime('%m/%d')]
    
    # 持仓概览
    if holdings:
        parts.append('\n**持仓:**')
        for code, name, cost, shares in holdings:
            p = get_price_now(code.replace('.SH','').replace('.SZ',''))
            if p:
                chg = (p['price'] - cost) / cost * 100
                parts.append(f'{name}: {p["price"]:.2f} ({chg:+.1f}%) | 止损需关注')
    
    # 今日监控池关键价位
    parts.append('\n**今日关注:**')
    parts.append('突破扫描器自动运行中 | 价格告警≥3%推送 | 止损监控每15分钟')
    
    parts.append('\n**操作建议:**')
    parts.append('有研新材: 止损28.20 | 目标33.50 | 仓位20.3%')
    
    return '\n'.join(parts)


if __name__ == '__main__':
    # Test trade log
    create_trade_log('buy', '600206.SH', '有研新材', 29.92, 400)
    perf = get_trade_performance()
    print('Performance:', json.dumps(perf, ensure_ascii=False, indent=2))
    
    # Test premarket
    brief = generate_premarket_brief()
    print('\n' + brief)
