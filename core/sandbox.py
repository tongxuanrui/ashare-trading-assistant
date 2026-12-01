"""交易沙盒 + 多模型辩论 核心模块
- simulated_trades 表: K2.6 推荐的模拟交易
- debate_log 表: DeepSeek vs K2.6 分歧记录
- 每笔推荐自动记录, 收盘自动复盘
"""
import sqlite3, json
from datetime import datetime
from typing import Optional

from core.database import DB_PATH

def init_sandbox():
    """初始化沙盒表"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    
    cur.execute("""
        CREATE TABLE IF NOT EXISTS simulated_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, name TEXT,
            action TEXT,           -- buy / sell
            price REAL,            -- 推荐价位
            quantity INTEGER,      -- 推荐股数
            position_pct REAL,     -- 推荐仓位%
            confidence INTEGER,    -- K2.6信心分 0-100
            stop_loss REAL,        -- 止损价
            target REAL,           -- 止盈价
            reason TEXT,           -- 推荐理由
            source TEXT,           -- k26 / scanner / debate
            trade_date TEXT,       -- 推荐日期
            created_at TEXT DEFAULT (datetime('now','localtime')),
            
            -- 实际结果(收盘填充)
            actual_entry REAL,     -- 实际买入价
            actual_exit REAL,      -- 实际卖出价
            exit_date TEXT,        -- 卖出日期
            pnl REAL,              -- 盈亏
            pnl_pct REAL,          -- 盈亏%
            hit_stop INTEGER,      -- 是否触发止损
            hit_target INTEGER,    -- 是否触发止盈
            status TEXT DEFAULT 'pending'  -- pending/executed/closed/wrong
        )
    """)
    
    cur.execute("""
        CREATE TABLE IF NOT EXISTS debate_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, name TEXT,
            question TEXT,         -- 分析问题
            ds_conclusion TEXT,    -- DeepSeek结论
            k26_conclusion TEXT,   -- K2.6结论
            ds_confidence INTEGER, -- DS信心分
            k26_confidence INTEGER,-- K26信心分
            agreement INTEGER,     -- 1=一致 0=分歧
            winner TEXT,           -- 事后验证谁对 (ds/k26/tie)
            trade_date TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )
    """)
    
    conn.commit()
    conn.close()
    print("Sandbox tables created")


def record_sim_trade(code: str, name: str, action: str, price: float,
                     quantity: int, position_pct: float, confidence: int,
                     stop_loss: float, target: float, reason: str,
                     source: str = 'k26') -> int:
    """记录一笔模拟交易"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    today = datetime.now().strftime('%Y-%m-%d')
    
    cur.execute("""INSERT INTO simulated_trades
        (code, name, action, price, quantity, position_pct, confidence,
         stop_loss, target, reason, source, trade_date)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (code, name, action, price, quantity, position_pct, confidence,
         stop_loss, target, reason, source, today))
    conn.commit()
    tid = cur.lastrowid
    conn.close()
    return tid


def close_sim_trade(trade_id: int, exit_price: float, exit_date: str = None):
    """结算模拟交易"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    
    cur.execute("SELECT * FROM simulated_trades WHERE id=?", (trade_id,))
    trade = cur.fetchone()
    if not trade:
        conn.close()
        return
    
    entry = trade[4]  # price
    qty = trade[5]
    stop = trade[8]
    target = trade[9]
    
    pnl = (exit_price - entry) * qty
    pnl_pct = (exit_price - entry) / entry * 100
    
    exit_d = exit_date or datetime.now().strftime('%Y-%m-%d')
    
    cur.execute("""UPDATE simulated_trades SET
        actual_exit=?, exit_date=?, pnl=?, pnl_pct=?,
        hit_stop=?, hit_target=?, status='closed'
        WHERE id=?""",
        (exit_price, exit_d, pnl, round(pnl_pct,2),
         1 if exit_price <= stop else 0,
         1 if exit_price >= target else 0,
         trade_id))
    conn.commit()
    conn.close()
    return pnl


def record_debate(code: str, name: str, question: str,
                  ds_conclusion: str, k26_conclusion: str,
                  ds_confidence: int, k26_confidence: int) -> int:
    """记录一次多模型辩论"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    today = datetime.now().strftime('%Y-%m-%d')
    
    agree = 1 if ds_conclusion[:3] == k26_conclusion[:3] else 0
    
    cur.execute("""INSERT INTO debate_log
        (code, name, question, ds_conclusion, k26_conclusion,
         ds_confidence, k26_confidence, agreement, trade_date)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        (code, name, question, ds_conclusion[:200], k26_conclusion[:200],
         ds_confidence, k26_confidence, agree, today))
    conn.commit()
    tid = cur.lastrowid
    conn.close()
    return tid


def get_sandbox_stats() -> dict:
    """沙盒统计"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    
    cur.execute("SELECT COUNT(*) FROM simulated_trades")
    total = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM simulated_trades WHERE status='closed'")
    closed = cur.fetchone()[0]
    
    cur.execute("SELECT SUM(pnl), AVG(pnl_pct), COUNT(*) FROM simulated_trades WHERE status='closed' AND pnl IS NOT NULL")
    pnl_info = cur.fetchone()
    
    cur.execute("SELECT COUNT(*) FROM simulated_trades WHERE pnl>0 AND status='closed'")
    win_count = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM debate_log WHERE agreement=1")
    agree = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM debate_log")
    debate_total = cur.fetchone()[0]
    
    conn.close()
    
    return {
        'total_trades': total,
        'closed_trades': closed,
        'total_pnl': pnl_info[0] or 0,
        'avg_pnl_pct': round(pnl_info[1] or 0, 2),
        'win_count': win_count,
        'debate_total': debate_total,
        'debate_agree': agree,
        'agree_rate': round(agree/debate_total*100, 1) if debate_total > 0 else 0,
    }


if __name__ == '__main__':
    init_sandbox()
    print("Sandbox ready")
