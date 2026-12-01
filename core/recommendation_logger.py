"""K2.6推荐记录器 — 每次分析结论自动入库,支撑自进化"""
import sqlite3, datetime, json

DB = './data/openclaw.db'

def log_recommendation(agent_id: str, code: str, name: str = '', price: float = 0,
                       target: float = 0, stop_loss: float = 0, confidence: float = 0,
                       reasoning: str = '', signals: str = '', expected_days: int = 1):
    """记录K2.6推荐,用于盘后回退验证和准确率统计"""
    try:
        c = sqlite3.connect(DB)
        cur = c.cursor()
        rec_id = f'{code}_{datetime.datetime.now().strftime("%Y%m%d%H%M%S")}'
        cur.execute("""INSERT INTO recommendations 
            (timestamp,recommendation_id,agent_id,recommendation_type,
             stock_code,stock_name,current_price,target_price,stop_loss_price,
             confidence,reasoning,technical_signals,expected_days,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (datetime.datetime.now().isoformat(), rec_id, agent_id, '建仓',
             code, name, price, target, stop_loss,
             confidence, reasoning, signals, expected_days,
             datetime.datetime.now().isoformat()))
        c.commit()
        c.close()
        return True
    except Exception as e:
        print('log_recommendation error:', e)
        return False

def log_outcome(code: str, buy_price: float, sell_price: float, 
                actual_days: int = 0, exit_reason: str = ''):
    """记录交易结果,用于回测验证"""
    try:
        c = sqlite3.connect(DB)
        cur = c.cursor()
        pnl = (sell_price - buy_price) / buy_price * 100
        cur.execute("""UPDATE recommendations SET 
            actual_result=?, actual_return=?, actual_days=?,
            exit_price=?, exit_reason=?, accuracy_score=?, updated_at=?
            WHERE stock_code=? AND current_price=?
            ORDER BY created_at DESC LIMIT 1""",
            ('盈' if pnl > 0 else '亏' if pnl < 0 else '平',
             round(pnl, 2), actual_days, sell_price, exit_reason,
             round(max(0, min(100, 50 + pnl * 10)), 1),  # 简单的-5%~+5%映射50-100分
             datetime.datetime.now().isoformat(),
             code, buy_price))
        c.commit()
        c.close()
        return True
    except Exception as e:
        print('log_outcome error:', e)
        return False

def get_accuracy_stats(days: int = 30) -> dict:
    """获取近期推荐准确率统计"""
    c = sqlite3.connect(DB)
    cur = c.cursor()
    cur.execute(f"""SELECT 
        COUNT(*) as total,
        SUM(CASE WHEN actual_result='盈' THEN 1 ELSE 0 END) as wins,
        SUM(CASE WHEN actual_result='亏' THEN 1 ELSE 0 END) as losses,
        AVG(CASE WHEN actual_return IS NOT NULL THEN actual_return END) as avg_return
        FROM recommendations WHERE created_at > datetime('now','-{days} days')
        AND actual_result IS NOT NULL""")
    r = cur.fetchone()
    c.close()
    if not r or r[0] == 0:
        return {'total': 0, 'wins': 0, 'losses': 0, 'win_rate': 0, 'avg_return': 0}
    return {
        'total': r[0], 'wins': r[1] or 0, 'losses': r[2] or 0,
        'win_rate': round((r[1] or 0) / r[0] * 100, 1) if r[0] else 0,
        'avg_return': round(r[3] or 0, 2),
    }

if __name__ == '__main__':
    stats = get_accuracy_stats()
    print('准确率统计:', stats)
    # 测试写入
    log_recommendation('K2.6', '601899', '紫金矿业', 30.93, 32.40, 29.30, 5.5,
                       'B/S=1.26黄金避险,MA20压制风险', 'B/S=1.26,黄金共振')
    print('写入测试完成')
