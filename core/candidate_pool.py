# -*- coding: utf-8 -*-
"""
候选池管理 v2 — 基于日稳定度的晋级判定

日稳定度: 当天4次快照(9:30/10:00/14:30/15:00)中出现了几次
  4/4=全天领涨  3/4=稳健  2/4=勉强  1/4=一日游

晋级条件: 连续3天日稳定度>=2 (>=50%)
淘汰条件: 连续2天日稳定度=0 或 最高稳定度<2超过5天
"""
import sqlite3
from datetime import datetime, timedelta

DB = './data/stock_scanner.db'
SNAPSHOT_TIMES = ['09:30', '10:00', '13:02', '14:10', '14:30', '15:00']


def ensure_tables():
    conn = sqlite3.connect(DB, timeout=5)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS candidate_pool (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE,
            name TEXT,
            first_seen TEXT,
            last_seen TEXT,
            appear_count INTEGER DEFAULT 1,
            consecutive_days INTEGER DEFAULT 1,
            daily_stability INTEGER DEFAULT 0,
            best_score INTEGER DEFAULT 0,
            best_pct REAL DEFAULT 0,
            status TEXT DEFAULT 'candidate',
            promoted_date TEXT,
            sector TEXT,
            notes TEXT
        )
    """)
    conn.commit()
    conn.close()


def _calc_daily_stability(code, scan_date):
    """日稳定度: 4次快照中出现在Top30的次数(0-4)"""
    conn = sqlite3.connect(DB, timeout=5)
    try:
        hits = 0
        for snap in SNAPSHOT_TIMES:
            row = conn.execute("""
                SELECT rank FROM scanner_track 
                WHERE code=? AND scan_date=? AND snapshot_time=? AND rank > 0 AND rank <= 30
            """, (code, scan_date, snap)).fetchone()
            if row:
                hits += 1
        return hits
    except:
        return 0
    finally:
        conn.close()


def update_candidate_pool(scanner_results, scan_date):
    """
    scanner_results: 必须是15:00快照的结果 (权威排名)
    日稳定度从scanner_track表计算, 不依赖单次快照
    """
    ensure_tables()
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row

    # 1. 更新今天出现的股票
    for s in scanner_results:
        code = s['code']
        row = conn.execute("SELECT * FROM candidate_pool WHERE code=?", (code,)).fetchone()

        # 算今天的日稳定度
        stability = _calc_daily_stability(code, scan_date)
        if stability == 0:
            stability = 1  # 至少今天收盘进Top30了

        if row:
            last = row['last_seen']
            last_date = datetime.strptime(last, '%Y-%m-%d')
            today = datetime.strptime(scan_date, '%Y-%m-%d')
            delta = (today - last_date).days

            cons = row['consecutive_days'] + 1 if delta == 1 else 1

            conn.execute("""
                UPDATE candidate_pool SET 
                    last_seen=?, appear_count=appear_count+1,
                    consecutive_days=?, daily_stability=MAX(daily_stability, ?),
                    best_score=MAX(best_score, ?), best_pct=MAX(best_pct, ?)
                WHERE code=?
            """, (scan_date, cons, stability, s['score'], abs(s['pct_chg']), code))
        else:
            conn.execute("""
                INSERT INTO candidate_pool (code, name, first_seen, last_seen,
                    appear_count, consecutive_days, daily_stability, best_score, best_pct)
                VALUES (?,?,?,?,1,1,?,?,?)
            """, (code, s.get('name', ''), scan_date, scan_date,
                  stability, s['score'], s.get('pct_chg', 0)))

    # 2. 晋级: 连续3天, 且平均日稳定度>=2
    promotions = conn.execute("""
        SELECT * FROM candidate_pool 
        WHERE consecutive_days >= 3 AND status='candidate'
        AND daily_stability >= 2
        ORDER BY consecutive_days DESC, daily_stability DESC, best_score DESC
    """).fetchall()

    promoted = []
    for p in promotions:
        conn.execute("""
            UPDATE candidate_pool SET status='promoted', 
            promoted_date=?, notes=?
            WHERE code=?
        """, (scan_date, f"连{p['consecutive_days']}天 稳定度{p['daily_stability']}/4", p['code']))
        promoted.append(dict(p))

    if promoted:
        auto_promote_to_main_pool(promoted, scan_date)

    # 3. 淘汰: 连续2天0次出现
    expired = conn.execute("""
        UPDATE candidate_pool SET status='expired', notes='连续未出现,淘汰'
        WHERE status='candidate' AND consecutive_days = 1 
        AND last_seen < ?
    """, (scan_date,)).rowcount

    total = conn.execute("SELECT count(*) FROM candidate_pool WHERE status='candidate'").fetchone()[0]

    conn.commit()
    conn.close()

    return {'total_candidates': total, 'promoted': promoted, 'expired': expired}


def get_warming_candidates():
    """连中2天+日稳定度>=2的预热候选"""
    conn = sqlite3.connect(DB, timeout=5)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""
        SELECT * FROM candidate_pool 
        WHERE status='candidate' AND consecutive_days = 2 AND daily_stability >= 2
        ORDER BY daily_stability DESC, best_score DESC LIMIT 10
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_promotion_suggestions():
    conn = sqlite3.connect(DB, timeout=5)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""
        SELECT * FROM candidate_pool 
        WHERE status='candidate' AND consecutive_days >= 2 AND daily_stability >= 2
        ORDER BY consecutive_days DESC, daily_stability DESC LIMIT 10
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def format_warming_alert(candidates):
    if not candidates:
        return None
    lines = ["[候选池·连中2天·关注]"]
    for c in candidates[:8]:
        stability_bar = '●' * c['daily_stability'] + '○' * (6 - c['daily_stability'])
        lines.append(f"  {c['name']}({c['code']}) 稳定度{stability_bar} {c['best_score']}分 {c['best_pct']:+.1f}%")
    lines.append("  -> 明天再中1次+稳定度>=2自动升主池")
    return '\n'.join(lines)


def format_promotion_alert(promotions):
    if not promotions:
        return None
    lines = ["[候选池·自动升主池]"]
    for p in promotions[:5]:
        stability_bar = '●' * p['daily_stability'] + '○' * (4 - p['daily_stability'])
        lines.append(f"  {p['name']}({p['code']}) 连{p['consecutive_days']}天 稳定度{stability_bar}")
        lines.append(f"  -> 已自动加入主池+L2订阅+明天重点监测")
    return '\n'.join(lines)


def auto_promote_to_main_pool(promoted, scan_date):
    import sys
    sys.path.insert(0, '.')
    from core.db.watchlist import add_to_watchlist

    for p in promoted:
        code = p['code']
        name = p['name']
        add_to_watchlist(code, name, "monitor")

        # Candidate promotion updates business watchlist metadata only.
        # The exact MQTT pool is published atomically through PostgreSQL by
        # dynamic_pool_publisher; ad-hoc additions must not mutate it.



def get_candidate_stats():
    conn = sqlite3.connect(DB, timeout=5)
    conn.row_factory = sqlite3.Row
    stats = {
        'total': conn.execute("SELECT count(*) FROM candidate_pool WHERE status='candidate'").fetchone()[0],
        'promoted': conn.execute("SELECT count(*) FROM candidate_pool WHERE status='promoted'").fetchone()[0],
        'expired': conn.execute("SELECT count(*) FROM candidate_pool WHERE status='expired'").fetchone()[0],
    }
    hot = conn.execute("""
        SELECT code, name, consecutive_days, daily_stability, best_score, best_pct 
        FROM candidate_pool WHERE status='candidate' AND consecutive_days >= 2 AND daily_stability >= 2
        ORDER BY consecutive_days DESC, daily_stability DESC LIMIT 10
    """).fetchall()
    stats['hot'] = [dict(r) for r in hot]
    conn.close()
    return stats
