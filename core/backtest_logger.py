# -*- coding: utf-8 -*-
"""
回测验证闭环 v1.0
记录: v5.2选股 → Hermes审核 → 最终决策 → 次日验证
"""
import sqlite3
from datetime import datetime, timedelta

DB_PATH = './data/openclaw.db'


def log_screening_run(node: str, total_stocks: int, green_count: int):
    """记录每次v5.2运行"""
    from core.business_config import set as set_business_config
    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    set_business_config(
        f"screening_{now}", f"{node}|{total_stocks}只|GREEN{green_count}只"
    )


def log_pick_full(code: str, name: str, score: int, scores_detail: str,
                  pct_chg: float, rsi: float, pma20: float, macd: str,
                  l2_net: float, l2_big: float, behavior: str, b_conf: int,
                  sentiment: str = '-', hermes_result: str = None,
                  final_decision: str = None, decision_reason: str = None):
    """
    完整选股记录 — v5.2→Hermes→最终决策全链条
    
    hermes_result: '通过'/'否决'/None(未审核)
    final_decision: '买入'/'放弃'/'观察'/None(未决定)
    decision_reason: 决策理由
    """
    db = sqlite3.connect(DB_PATH)
    today = datetime.now().strftime('%Y-%m-%d')
    
    # 检查stock_picks表结构, 不够就ALTER
    cols = [c[1] for c in db.execute("PRAGMA table_info(stock_picks)").fetchall()]
    for col_name, col_type in [
        ('scores_detail', 'TEXT'), ('rsi', 'REAL'), ('pma20', 'REAL'), 
        ('macd_label', 'TEXT'), ('l2_net', 'REAL'), ('l2_big', 'REAL'),
        ('behavior', 'TEXT'), ('b_conf', 'INTEGER'), ('sentiment', 'TEXT'),
        ('hermes_result', 'TEXT'), ('final_decision', 'TEXT'), 
        ('decision_reason', 'TEXT')
    ]:
        if col_name not in cols:
            try:
                db.execute(f"ALTER TABLE stock_picks ADD COLUMN {col_name} {col_type}")
            except:
                pass
    
    db.execute("""
        INSERT OR REPLACE INTO stock_picks 
        (date, code, name, strategy, score, pct_chg, 
         scores_detail, rsi, pma20, macd_label, l2_net, l2_big,
         behavior, b_conf, sentiment, hermes_result, 
         final_decision, decision_reason,
         result_1d, result_3d, result_5d)
        VALUES (?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?,
                NULL, NULL, NULL)
    """, (today, code, name, 'v5.2', score, round(pct_chg,2),
          scores_detail, round(rsi,1), round(pma20,2), macd, 
          round(l2_net,0), round(l2_big,0),
          behavior, b_conf, sentiment, hermes_result,
          final_decision, decision_reason))
    db.commit()
    db.close()


def update_hermes_result(code: str, result: str):
    """回填Hermes审核结果"""
    db = sqlite3.connect(DB_PATH)
    today = datetime.now().strftime('%Y-%m-%d')
    db.execute("""
        UPDATE stock_picks SET hermes_result = ? 
        WHERE code = ? AND date = ? AND strategy = 'v5.2'
    """, (result, code, today))
    db.commit(); db.close()


def update_final_decision(code: str, decision: str, reason: str = ''):
    """回填最终买卖决策"""
    db = sqlite3.connect(DB_PATH)
    today = datetime.now().strftime('%Y-%m-%d')
    db.execute("""
        UPDATE stock_picks SET final_decision = ?, decision_reason = ?
        WHERE code = ? AND date = ? AND strategy = 'v5.2'
    """, (decision, reason, code, today))
    db.commit(); db.close()


def log_trade_full(code: str, name: str, action: str, quantity: int,
                   price: float, cost_price: float = None, reason: str = '',
                   owner: str = 'default'):
    """完整交易记录"""
    from core.l2_pg import connection
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    if cost_price is None and action == 'buy':
        cost_price = price
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO holdings(
                    ts,code,name,action,quantity,price,cost_price,reason,owner
                ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (
                now, code, name, action, quantity, price, cost_price,
                reason, owner
            ))


def backfill_performance(date: str = None):
    """回填T+1/T+3/T+5收益"""
    if date is None:
        date = datetime.now().strftime('%Y-%m-%d')
    
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    
    # 找需要回填的pick (至少已过1天)
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    picks = db.execute("""
        SELECT id, code, date FROM stock_picks 
        WHERE date <= ? AND result_1d IS NULL AND strategy = 'v5.2'
    """, (yesterday,)).fetchall()
    
    filled = 0
    for p in picks:
        # 找T+1日的pct_chg
        days = db.execute("""
            SELECT trade_date, pct_chg FROM cache_daily 
            WHERE code = ? AND trade_date > ?
            ORDER BY trade_date ASC LIMIT 5
        """, (p['code'], p['date'])).fetchall()
        
        if len(days) >= 1:
            db.execute("UPDATE stock_picks SET result_1d = ? WHERE id = ?",
                       (days[0]['pct_chg'], p['id']))
            filled += 1
        if len(days) >= 3:
            # T+3: 累积收益 (从T日收盘到T+3日收盘)
            cum = 1.0
            for d in days[:3]:
                cum *= (1 + d['pct_chg'] / 100)
            db.execute("UPDATE stock_picks SET result_3d = ? WHERE id = ?",
                       (round((cum-1)*100, 2), p['id']))
        if len(days) >= 5:
            cum = 1.0
            for d in days[:5]:
                cum *= (1 + d['pct_chg'] / 100)
            db.execute("UPDATE stock_picks SET result_5d = ? WHERE id = ?",
                       (round((cum-1)*100, 2), p['id']))
    
    db.commit()
    
    # 统计胜率
    stats = db.execute("""
        SELECT COUNT(*) as total,
               SUM(CASE WHEN result_1d > 0 THEN 1 ELSE 0 END) as wins_1d,
               SUM(CASE WHEN result_3d > 0 THEN 1 ELSE 0 END) as wins_3d,
               SUM(CASE WHEN result_5d > 0 THEN 1 ELSE 0 END) as wins_5d,
               AVG(result_1d) as avg_1d,
               AVG(result_3d) as avg_3d,
               AVG(result_5d) as avg_5d
        FROM stock_picks WHERE result_1d IS NOT NULL AND strategy = 'v5.2'
    """).fetchone()
    
    if stats['total'] > 0:
        print(f"回填: {filled}条 | 累计{stats['total']}次GREEN")
        print(f"  T+1胜率{stats['wins_1d']/stats['total']*100:.0f}% 均{stats['avg_1d']:+.2f}%")
        print(f"  T+3胜率{stats['wins_3d']/stats['total']*100:.0f}% 均{stats['avg_3d']:+.2f}%")
        print(f"  T+5胜率{stats['wins_5d']/stats['total']*100:.0f}% 均{stats['avg_5d']:+.2f}%")
    else:
        print(f"回填: {filled}条 | 暂无统计数据")
    
    db.close()
    return {'total': stats['total'], 'wins': stats['wins'], 'avg': stats['avg_return']}


def get_win_rate_stats():
    """获取胜率统计"""
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    stats = db.execute("""
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN result_1d > 0 THEN 1 ELSE 0 END) as wins,
            SUM(CASE WHEN result_1d > 0 AND hermes_result = '通过' THEN 1 ELSE 0 END) as hermes_wins,
            SUM(CASE WHEN hermes_result = '通过' THEN 1 ELSE 0 END) as hermes_total,
            AVG(result_1d) as avg_return,
            AVG(CASE WHEN hermes_result = '通过' THEN result_1d ELSE NULL END) as hermes_avg
        FROM stock_picks 
        WHERE result_1d IS NOT NULL AND strategy = 'v5.2'
    """).fetchone()
    db.close()
    return dict(stats)


if __name__ == '__main__':
    # 补录昨天
    log_pick_full('603728.SH', '鸣志电器', 87, 'ma=18 macd=10 l2=15 amp=10 rsi=15 sector=6 mom=10 vol=3',
                  2.10, 48, -1.3, '多头回调', 2783, 352, '共振买入', 85,
                  hermes_result='通过', final_decision='买入', 
                  decision_reason='Hermes五过一唯一通过, MA20贴线+RSI48+L2共振')
    
    log_pick_full('600206.SH', '有研新材', 90, 'ma=18 macd=10 l2=13 amp=15 rsi=11 sector=8 mom=10 vol=5',
                  5.24, 40, -2.1, '多头回调', -1423, 195, '洗盘吸筹', 80,
                  hermes_result='否决', final_decision='放弃',
                  decision_reason='已涨5.2%+盈亏比差+L2洗盘证据弱')
    
    log_pick_full('000938.SZ', '紫光股份', 84, 'ma=18 macd=4 l2=15 amp=15 rsi=11 sector=8 mom=8 vol=5',
                  3.90, 31, -4.6, '零轴附近', 44344, 992, '共振买入', 85,
                  hermes_result='否决', final_decision='放弃',
                  decision_reason='昨清仓+MA20偏离+追高陷阱')
    
    log_pick_full('300339.SZ', '润和软件', 80, 'ma=18 macd=4 l2=13 amp=15 rsi=15 sector=4 mom=7 vol=4',
                  0.30, 42, -3.7, '零轴附近', -1973, 48, '洗盘吸筹', 80,
                  hermes_result='否决', final_decision='放弃',
                  decision_reason='冲高回落+L2流出+无资金推动')
    
    log_pick_full('002747.SZ', '埃斯顿', 80, 'ma=10 macd=10 l2=15 amp=10 rsi=10 sector=10 mom=10 vol=5',
                  7.23, 61, 9.9, '多头回调', 18122, 68, '共振买入', 85,
                  hermes_result='否决', final_decision='放弃',
                  decision_reason='已涨7.2%+MA20+10%+做T禁区')
    
    log_trade_full('603728', '鸣志电器', 'buy', 470, 63.82, reason='v5.2#2+Hermes唯一通过')
    log_trade_full('603728', '鸣志电器', 'sell', 235, 65.43, cost_price=63.82, reason='第一目标64.66达成,售半')
    
    # 回填验证: 检查6/3的GREEN今天表现如何
    backfill_performance('2026-06-03')
    
    print("Done - 全闭环记录完成")
