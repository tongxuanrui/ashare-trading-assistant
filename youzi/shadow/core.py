# -*- coding: utf-8 -*-
"""统一影子记账框架 —— v5.2 / v6.2 / 雷达 / 未来 v7.2 共用一套。

设计: 各策略只调 record() 提交信号; 回填(backfill)/战绩(stats) 集中在此, 不再各写各的。
表 `shadow`(youzi.db)。结算: D+1开盘买入 → 同时算多持有期(D+1收/D+2开/D+2收/D+3收/D+5收),
每个信号自带 exit_rule 选"主收益口径"(v6.2 R1/R3=D2O, R2=D3C; 雷达=D2O)。
**不碰任何交易逻辑**, 只做记账。
用法: python -m youzi.shadow.core [migrate|backfill|stats] [策略]
"""
import sys
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
from youzi.db import get_conn

_DDL = """
CREATE TABLE IF NOT EXISTS shadow (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  strategy TEXT NOT NULL,             -- v5.2 / v6.2 / 雷达 / v7.2 ...
  trade_date TEXT NOT NULL,
  code TEXT NOT NULL, name TEXT, sector TEXT,
  rule TEXT,                          -- 策略内子类: R1/R2/R3 / 共振/走强 / GREEN ...
  tier TEXT,                          -- 持续/精英/高信/基础/弱
  stage TEXT, resonance TEXT, score INTEGER,
  big_net REAL, pbig_net REAL, pct_chg REAL, late_net REAL, board TEXT, reson INTEGER,
  exit_rule TEXT DEFAULT 'D2O',       -- 主收益口径: D2O=D+2开 / D3C=D+3收 / D5C=D+5收 / D2C / D1C
  entry_date TEXT, entry_open REAL,
  ret_d1c REAL, ret_d2o REAL, ret_d2c REAL, ret_d3c REAL, ret_d5c REAL,
  ret REAL, hit INTEGER,              -- ret=按exit_rule的主收益, hit=ret>0
  status TEXT DEFAULT 'open',
  created_at TEXT DEFAULT (datetime('now','localtime')), backfilled_at TEXT,
  UNIQUE(strategy, trade_date, code, rule)
);
CREATE INDEX IF NOT EXISTS idx_shadow_strat ON shadow(strategy, status);
CREATE INDEX IF NOT EXISTS idx_shadow_date ON shadow(trade_date);
"""

# record() 接受的可选字段(其余忽略)
_FIELDS = ('name', 'sector', 'rule', 'tier', 'stage', 'resonance', 'score',
           'big_net', 'pbig_net', 'pct_chg', 'late_net', 'board', 'reson', 'exit_rule')


def ensure():
    c = get_conn(); c.executescript(_DDL); c.commit(); c.close()


def record(strategy, trade_date, code, conn=None, **f):
    """提交一个影子信号(status=open)。f 可含 _FIELDS。传 conn 则批量不自动提交。"""
    own = conn is None
    if own:
        ensure(); conn = get_conn()
    keys = ['strategy', 'trade_date', 'code'] + [k for k in _FIELDS if k in f]
    vals = [strategy, trade_date, str(code)[:6]] + [f[k] for k in _FIELDS if k in f]
    conn.execute(f"INSERT OR IGNORE INTO shadow ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})", vals)
    if own:
        conn.commit(); conn.close()


def backfill():
    """结算所有 open: D+1开买 → 各持有期收益; 主收益 ret 按 exit_rule。"""
    ensure(); conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT id,code,trade_date,exit_rule FROM shadow WHERE status='open'")]
    done = 0
    for r in rows:
        bs = [(d, o, cl) for d, o, cl in conn.execute(
            "SELECT trade_date,open,close FROM daily_bars WHERE code=? AND trade_date>? ORDER BY trade_date LIMIT 8",
            (r['code'], r['trade_date']))]
        if len(bs) < 2 or not bs[0][1] or not bs[1][1]:
            continue   # D+1/D+2 还没出
        eo = bs[0][1]
        d1c = (bs[0][2] - eo) / eo * 100 if bs[0][2] else None
        d2o = (bs[1][1] - eo) / eo * 100
        d2c = (bs[1][2] - eo) / eo * 100 if bs[1][2] else None
        d3c = (bs[2][2] - eo) / eo * 100 if len(bs) >= 3 else None
        d5c = (bs[4][2] - eo) / eo * 100 if len(bs) >= 5 else None
        er = r['exit_rule'] or 'D2O'
        ret = {'D1C': d1c, 'D2O': d2o, 'D2C': d2c, 'D3C': d3c, 'D5C': d5c}.get(er, d2o)
        if ret is None:
            continue   # 主口径还没到期(如D3C需到D+3), 留 open
        conn.execute("UPDATE shadow SET entry_date=?,entry_open=?,ret_d1c=?,ret_d2o=?,ret_d2c=?,ret_d3c=?,ret_d5c=?,"
                     "ret=?,hit=?,status='filled',backfilled_at=datetime('now','localtime') WHERE id=?",
                     (bs[0][0], eo, d1c, d2o, d2c, d3c, d5c, ret, 1 if ret > 0 else 0, r['id']))
        done += 1
    conn.commit(); conn.close()
    print(f"统一影子回填 {done} 条")
    return done


def stats(strategy=None):
    ensure(); conn = get_conn()

    def wr(where, params=()):
        r = conn.execute(f"SELECT COUNT(*),SUM(hit),AVG(ret) FROM shadow WHERE status='filled' {where}", params).fetchone()
        return f"已结{r[0]:>3}笔 胜率{(r[1] / r[0] * 100):4.0f}% 均{r[2]:+.2f}%" if r[0] else "已结0笔"
    str016 = [s[0] for s in conn.execute("SELECT DISTINCT strategy FROM shadow ORDER BY strategy")]
    L = ["【统一影子战绩(live样本外)】"]
    for st in ([strategy] if strategy else str016):
        pend = conn.execute("SELECT COUNT(*) FROM shadow WHERE strategy=? AND status='open'", (st,)).fetchone()[0]
        L.append(f"■ {st}: {wr('AND strategy=?', (st,))} | 待回填{pend}")
        for t, n in conn.execute("SELECT tier,COUNT(*) FROM shadow WHERE strategy=? AND status='filled' AND tier IS NOT NULL GROUP BY tier", (st,)):
            L.append(f"    {t}: {wr('AND strategy=? AND tier=?', (st, t))}")
        rc = conn.execute("SELECT COUNT(*) FROM shadow WHERE strategy=? AND reson=1 AND status='filled'", (st,)).fetchone()[0]
        if rc:
            L.append(f"    🔥共振: {wr('AND strategy=? AND reson=1', (st,))}")
    conn.close()
    out = '\n'.join(L); print(out); return out


def migrate():
    """一次性迁移: rule_shadow(live→v6.2 / v5.2_GREEN→v5.2) + radar_shadow(→雷达) 并入 shadow。幂等(INSERT OR IGNORE)。"""
    ensure(); conn = get_conn()
    n = {'v6.2': 0, 'v5.2': 0, '雷达': 0}
    # v6.2: rule_shadow source='live'
    for r in conn.execute("SELECT * FROM rule_shadow WHERE source='live'"):
        record('v6.2', r['trade_date'], r['code'], conn=conn, name=r['name'], rule=r['rule'], tier=r['big_tier'],
               stage=r['stage'], resonance=r['resonance'], score=r['score'], big_net=r['big_net'], pbig_net=r['pbig_net'],
               pct_chg=r['pct_chg'], late_net=r['late_net'], board=r['board'], exit_rule='D3C' if r['rule'] == 'R2' else 'D2O')
        n['v6.2'] += 1
    # v5.2: rule_shadow rule='v5.2_GREEN'
    for r in conn.execute("SELECT * FROM rule_shadow WHERE rule='v5.2_GREEN'"):
        record('v5.2', r['trade_date'], r['code'], conn=conn, name=r['name'], rule='GREEN', stage=r['stage'],
               score=r['score'], big_net=r['big_net'], pct_chg=r['pct_chg'], exit_rule='D2O')
        n['v5.2'] += 1
    # 雷达: radar_shadow (保留已结算的 ret/status)
    try:
        cols = {c[1] for c in conn.execute("PRAGMA table_info(radar_shadow)")}
        if cols:
            for r in conn.execute("SELECT * FROM radar_shadow"):
                conn.execute(
                    "INSERT OR IGNORE INTO shadow (strategy,trade_date,code,name,sector,rule,tier,score,big_net,reson,"
                    "exit_rule,entry_date,entry_open,ret_d2o,ret_d3c,ret_d5c,ret,hit,status,backfilled_at) "
                    "VALUES ('雷达',?,?,?,?,?,?,?,?,?,'D2O',?,?,?,?,?,?,?,?,?)",
                    (r['trade_date'], r['code'], r['name'], r['sector'], '共振' if r['reson'] else '走强', r['v62_tier'],
                     r['score'], r['big_net'], r['reson'], r['entry_date'], r['entry_open'],
                     r['ret_d2o'], r['ret_d3c'], r['ret_d5c'], r['ret_d2o'], r['hit'], r['status'], r['backfilled_at']))
                n['雷达'] += 1
    except Exception as e:
        print(f"雷达迁移异常: {str(e)[:60]}")
    conn.commit(); conn.close()
    print(f"迁移完成: v6.2 {n['v6.2']} / v5.2 {n['v5.2']} / 雷达 {n['雷达']} 条")
    return n


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    cmd = a[0] if a else 'stats'
    if cmd == 'migrate':
        migrate()
    elif cmd == 'backfill':
        backfill()
    else:
        stats(a[1] if len(a) > 1 else None)


if __name__ == '__main__':
    main()
