"""A/B对比日志表"""
import sqlite3
from datetime import datetime

from core.database import DB_PATH

def init_ab_log():
    c = sqlite3.connect(DB)
    cur = c.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ab_analysis_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT DEFAULT (datetime('now','localtime')),
            stock_code TEXT,
            stock_name TEXT,
            question TEXT,
            k26_verdict TEXT,
            k26_entry REAL,
            k26_stop REAL,
            k26_confidence INTEGER,
            k26_seconds INTEGER,
            hermes_verdict TEXT,
            hermes_entry REAL,
            hermes_stop REAL,
            hermes_seconds INTEGER,
            agreement BOOLEAN,
            winner TEXT
        )
    """)
    c.commit()
    c.close()

def log_ab_result(stock_code: str, stock_name: str, question: str,
                  k26: dict, hermes: dict) -> int:
    """记录一次A/B对比结果"""
    init_ab_log()
    
    agreement = k26.get('verdict','') == hermes.get('verdict','')
    # 谁耗时更短
    winner = 'tie'
    if k26.get('seconds',99) < hermes.get('seconds',99): winner = 'K26'
    elif hermes.get('seconds',99) < k26.get('seconds',99): winner = 'Hermes'
    
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("""INSERT INTO ab_analysis_log 
        (stock_code,stock_name,question,
         k26_verdict,k26_entry,k26_stop,k26_confidence,k26_seconds,
         hermes_verdict,hermes_entry,hermes_stop,hermes_seconds,
         agreement,winner)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (stock_code, stock_name, question[:200],
         k26.get('verdict',''), k26.get('entry',0), k26.get('stop',0), k26.get('confidence',0), k26.get('seconds',0),
         hermes.get('verdict',''), hermes.get('entry',0), hermes.get('stop',0), hermes.get('seconds',0),
         int(agreement), winner))
    conn.commit()
    rid = cur.lastrowid
    conn.close()
    return rid

if __name__ == '__main__':
    init_ab_log()
    # 记录今天第一轮
    rid = log_ab_result('002272','川润股份','建仓选择',
        k26={'verdict':'建仓','entry':19.15,'stop':18.50,'confidence':7,'seconds':37},
        hermes={'verdict':'建仓','entry':19.10,'stop':18.30,'seconds':12})
    print('Logged:',rid)
