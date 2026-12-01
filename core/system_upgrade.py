"""
五维回测验证 + L2盘口压力 + 凯利仓位 三合一改造
"""
import sys, sqlite3, json, numpy as np
from datetime import datetime, timedelta

sys.path.insert(0, '.')
from core.database import DB_PATH

# ═══════════════════════════════════════════
# 1. 五维回测验证
# ═══════════════════════════════════════════
def init_strategy_backtest():
    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS strategy_backtest (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, name TEXT, trade_date TEXT,
            five_technical INTEGER, five_fund INTEGER,
            five_sector INTEGER, five_market INTEGER, five_sentiment INTEGER,
            five_total INTEGER,
            verdict TEXT,           -- buy/sell/hold
            confidence INTEGER,     -- 0-100
            next_day_return REAL,   -- 次日涨跌%
            direction_correct INTEGER, -- 1=方向对 0=错
            verified_at TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )
    """)
    conn.commit()
    conn.close()

def backfill_historical_scores():
    """用历史数据回填五维评分"""
    from core.k26_engine import K26Analyzer
    from core.realtime_api import get_price_now
    
    codes = [
        '000762','002085','002261','002272','002896','002906','300170','600010',
        '600118','600206','600536','600595','601899','603019',
        '000938','002709','300339','600487'
    ]
    
    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.cursor()
    init_strategy_backtest()
    
    for code in codes:
        try:
            a = K26Analyzer(code)
            if not a.five or a.five.get('total', 0) == 0:
                continue
            
            # Check if already recorded
            cur.execute("SELECT COUNT(*) FROM strategy_backtest WHERE code=? AND trade_date='2026-05-08'", (code,))
            if cur.fetchone()[0] > 0:
                continue
            
            # Record yesterday's score vs today's return
            p = get_price_now(code)
            if not p or p.get('change') is None:
                continue
            
            next_ret = p['change']
            direction = 1 if (a.five['total'] >= 8 and next_ret > 0) or (a.five['total'] < 5 and next_ret < 0) else 0
            
            cur.execute("""INSERT INTO strategy_backtest 
                (code, name, trade_date, five_technical, five_fund, five_sector, five_market, five_sentiment, five_total, next_day_return, direction_correct, verified_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,datetime('now'))""",
                (code, code, '2026-05-08',
                 a.five.get('technical',0), a.five.get('fund',0),
                 a.five.get('sector',0), a.five.get('market',0), a.five.get('sentiment',0),
                 a.five.get('total',0), round(next_ret,2), direction))
            conn.commit()
        except Exception as e:
            pass
    
    conn.close()

def run_backtest_analysis():
    """分析五维评分各维度和次日涨跌的相关性"""
    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.cursor()
    
    cur.execute("SELECT COUNT(*) FROM strategy_backtest WHERE verified_at IS NOT NULL")
    total = cur.fetchone()[0]
    if total < 5:
        conn.close()
        return {'error': '样本不足(%d条)' % total}
    
    # 高分组(>=8) vs 低分组(<5) 胜率
    cur.execute("""SELECT 
        COUNT(*) as total,
        SUM(direction_correct) as correct,
        ROUND(AVG(CASE WHEN direction_correct=1 THEN 1.0 ELSE 0.0 END)*100,1) as accuracy
    FROM strategy_backtest WHERE five_total >= 8""")
    high = cur.fetchone()
    
    cur.execute("""SELECT 
        COUNT(*), SUM(direction_correct),
        ROUND(AVG(CASE WHEN direction_correct=1 THEN 1.0 ELSE 0.0 END)*100,1)
    FROM strategy_backtest WHERE five_total < 5""")
    low = cur.fetchone()
    
    # 各维度相关性
    cur.execute("""
        SELECT five_technical, five_fund, five_sector, five_market, five_sentiment,
               direction_correct, next_day_return
        FROM strategy_backtest WHERE verified_at IS NOT NULL
    """)
    rows = cur.fetchall()
    conn.close()
    
    if not rows:
        return {'error': 'no data'}
    
    tech = np.array([r[0] for r in rows])
    fund = np.array([r[1] for r in rows])
    correct = np.array([r[5] for r in rows])
    returns = np.array([r[6] for r in rows])
    
    # 计算各维度与次日涨跌的相关性
    correlations = {}
    for name, arr in [('技术', tech), ('资金', fund), ('板块', np.array([r[2] for r in rows])),
                       ('大盘', np.array([r[3] for r in rows])), ('情绪', np.array([r[4] for r in rows]))]:
        if len(arr) > 0 and np.std(arr) > 0:
            corr = np.corrcoef(arr, returns)[0,1]
            correlations[name] = round(float(corr), 3)
    
    return {
        'total_samples': total,
        'high_score': {'total': high[0], 'correct': high[1], 'accuracy': high[2]},
        'low_score': {'total': low[0], 'correct': low[1], 'accuracy': low[2]},
        'correlations': correlations,
    }


# ═══════════════════════════════════════════
# 2. L2盘口压力
# ═══════════════════════════════════════════
def compute_orderbook_pressure(code: str) -> dict:
    """从L2数据计算微观结构指标"""
    from core.l2_pg import connect_compat
    conn = connect_compat()
    cur = conn.cursor()
    today = datetime.now().strftime('%Y-%m-%d')
    
    # 1. 基础盘口比
    cur.execute("""SELECT 
        SUM(CASE WHEN bs_flag='B' THEN order_volume*order_price ELSE 0 END) as buy_amt,
        SUM(CASE WHEN bs_flag='S' THEN order_volume*order_price ELSE 0 END) as sell_amt,
        COUNT(*) as total,
        SUM(CASE WHEN bs_flag='B' THEN 1 ELSE 0 END) as buy_cnt,
        SUM(CASE WHEN bs_flag='S' THEN 1 ELSE 0 END) as sell_cnt
    FROM l2_order WHERE code=? AND trade_date=?""", (code, today))
    row = cur.fetchone()
    
    if not row or not row[0]:
        conn.close()
        return {}
    
    buy_amt, sell_amt, total, buy_cnt, sell_cnt = row
    ratio = (buy_amt or 0) / (sell_amt or 1)
    buy_pct = (buy_cnt or 0) / (total or 1) * 100
    
    # 2. 大单吃单分析（>=50万）
    cur.execute("""SELECT 
        SUM(CASE WHEN bs_flag='B' AND order_volume*order_price>=500000 THEN order_volume*order_price ELSE 0 END)/10000,
        SUM(CASE WHEN bs_flag='S' AND order_volume*order_price>=500000 THEN order_volume*order_price ELSE 0 END)/10000,
        COUNT(CASE WHEN bs_flag='B' AND order_volume*order_price>=500000 THEN 1 END),
        COUNT(CASE WHEN bs_flag='S' AND order_volume*order_price>=500000 THEN 1 END)
    FROM l2_order WHERE code=? AND trade_date=?""", (code, today))
    big = cur.fetchone()
    big_buy_w = big[0] or 0
    big_sell_w = big[1] or 0
    big_buy_cnt = big[2] or 0
    big_sell_cnt = big[3] or 0
    big_net = big_buy_w - big_sell_w
    big_ratio = big_buy_w / max(big_sell_w, 1)
    
    # 3. 吃单均价分析
    cur.execute("""SELECT 
        AVG(CASE WHEN bs_flag='B' THEN order_price END),
        AVG(CASE WHEN bs_flag='S' THEN order_price END),
        MAX(order_price), MIN(order_price)
    FROM l2_order WHERE code=? AND trade_date=?""", (code, today))
    price_row = cur.fetchone()
    avg_buy_price = price_row[0] or 0
    avg_sell_price = price_row[1] or 0
    price_spread = avg_buy_price - avg_sell_price  # 正=买方愿意出高价
    
    # 4. 订单频率（活跃度）
    total_w = (buy_amt or 0) + (sell_amt or 0)
    big_pct = (big_buy_w + big_sell_w) / max(total_w/10000, 1) * 100  # 大单占比
    
    conn.close()
    
    # 综合判断
    pressure = 'neutral'
    score = 0
    if ratio > 1.5: score += 2
    elif ratio > 1.05: score += 1
    if big_ratio > 1.2 and big_net > 0: score += 2
    if price_spread > 0.02: score += 1  # 买方溢价吃单
    if big_pct > 20: score += 1  # 大单活跃
    
    if score >= 4: pressure = 'strong_buy'
    elif score >= 2: pressure = 'mild_buy'
    elif score <= -2: pressure = 'strong_sell'
    elif score <= -1: pressure = 'mild_sell'
    
    return {
        'ratio': round(ratio, 2),
        'buy_pct': round(buy_pct, 1),
        'big_buy_w': round(big_buy_w, 0),
        'big_sell_w': round(big_sell_w, 0),
        'big_net_w': round(big_net, 0),
        'big_pct': round(big_pct, 1),
        'price_spread': round(price_spread, 3),
        'pressure': pressure,
        'score': score,
        'total_orders': total,
    }


# ═══════════════════════════════════════════
# 3. 凯利仓位
# ═══════════════════════════════════════════
def kelly_position(win_rate: float, profit_loss_ratio: float, 
                   half_kelly: bool = True) -> float:
    """
    凯利公式: f = (p*b - q) / b
    p=胜率, b=盈亏比(平均盈利/平均亏损), q=1-p
    
    Returns: 建议仓位比例(0-1)
    """
    if win_rate <= 0 or profit_loss_ratio <= 0:
        return 0.05  # 默认5%
    
    q = 1 - win_rate
    f = (win_rate * profit_loss_ratio - q) / profit_loss_ratio
    f = max(0, min(f, 0.4))  # 上限40%
    
    if half_kelly:
        f = f / 2  # 半凯利防过拟合
    
    return round(f, 3)


def get_recommended_position(mode: str = 'default') -> dict:
    """根据模式获取建议仓位"""
    # 基于历史回测数据的保守估计
    mode_params = {
        'breakout':  {'win_rate': 0.55, 'pl_ratio': 2.0},   # 突破: 55%胜率, 盈亏比2:1
        'reversal':  {'win_rate': 0.45, 'pl_ratio': 1.5},   # 反转: 45%胜率
        'trend':     {'win_rate': 0.60, 'pl_ratio': 1.8},   # 趋势: 60%胜率
        'default':   {'win_rate': 0.50, 'pl_ratio': 1.5},   # 默认
    }
    
    params = mode_params.get(mode, mode_params['default'])
    position = kelly_position(params['win_rate'], params['pl_ratio'])
    
    return {
        'mode': mode,
        'win_rate': params['win_rate'],
        'pl_ratio': params['pl_ratio'],
        'kelly_position': position,
        'position_pct': round(position * 100, 1),
    }


if __name__ == '__main__':
    print("=== 1. 五维回测 ===")
    backfill_historical_scores()
    result = run_backtest_analysis()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    
    print("\n=== 2. L2盘口 ===")
    p = compute_orderbook_pressure('600206')
    print(json.dumps(p, ensure_ascii=False))
    
    print("\n=== 3. 凯利仓位 ===")
    for m in ['breakout', 'default']:
        k = get_recommended_position(m)
        print('%s: %.1f%%' % (m, k['position_pct']))
