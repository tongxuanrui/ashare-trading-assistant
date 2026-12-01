"""
数据完整性校验 — 在分析任何股票之前前置检查
2026-06-07: fixed score/gaps uninitialized (P0)
"""
import sqlite3, os
from datetime import date
from core.l2_pg import fetchone

def check_data_integrity(code: str) -> dict:
    """
    返回 {pass:bool, score:int, gaps:list, can_analyze:bool}
    """
    score = 100
    gaps = []
    
    today = date.today().isoformat()
    db = sqlite3.connect('./data/openclaw.db')
    
    # K线检查
    k = db.execute("SELECT COUNT(*) FROM cache_daily WHERE code=? AND trade_date<=?",
                   (code, today)).fetchone()[0]
    if k >= 20:
        pass
    elif k >= 10:
        gaps.append(f'K线仅{k}日(需>=20)')
        score -= 12
    elif k >= 5:
        gaps.append(f'K线仅{k}日(严重不足)')
        score -= 25
    else:
        gaps.append(f'K线数据几乎为空({k}日)')
        score -= 40
    
    # L2数据检查
    l2 = fetchone("SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s",
                  (code.replace('.SH','').replace('.SZ',''), today))[0]
    if l2 == 0:
        gaps.append('今日无L2逐笔数据')
        score -= 20
    elif l2 < 1000:
        gaps.append(f'L2仅{l2}笔(需>=1000)')
        score -= 10
    
    db.close()
    
    can_analyze = score >= 70
    return {
        'pass': score >= 85,
        'score': score,
        'gaps': gaps,
        'can_analyze': can_analyze,
    }
