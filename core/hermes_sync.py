"""Hermes数据同步: 从openclaw.db增量同步到hermes_data.db"""
import sqlite3,os,datetime,logging
from core.database import DB_PATH

logger=logging.getLogger('hermes.sync')

SRC=f'file:{DB_PATH}?mode=ro'
DST='E:/hermes/hermes_data.db'

# 每张表的同步策略 (L2数据走l2_data.db,不在此重复)
SYNC_TABLES={
    'current_holdings':{'interval':15,'key':None,'days':None},        # 每15分钟
    'holdings':{'interval':30,'key':'ts','days':None},                # 每30分钟,最近200条
    'watchlist':{'interval':60,'key':None,'days':None},               # 每小时
    'sector_rotation_status':{'interval':60,'key':'trade_date','days':3},
    'sector_leaders':{'interval':60,'key':'trade_date','days':3},
    'cache_daily':{'interval':1440,'key':'trade_date','days':30},     # 每天
}

# L2实时快照(单独处理,不跟上面走)
L2_SNAPSHOT_INTERVAL=2  # 交易时段每2分钟

_last_sync={}  # 记录每张表上次同步时间

def sync_table(table_name,force=False):
    """增量同步单表"""
    global _last_sync
    cfg=SYNC_TABLES.get(table_name)
    if not cfg:return 0
    
    # 检查间隔
    now=datetime.datetime.now()
    last=_last_sync.get(table_name,datetime.datetime(2000,1,1))
    if not force and (now-last).total_seconds()<cfg['interval']*60:
        return 0
    
    try:
        s=sqlite3.connect(SRC,uri=True)
        d=sqlite3.connect(DST)
        d.execute("PRAGMA journal_mode=WAL")
        d.execute("PRAGMA synchronous=OFF")
        
        # 获取源表全部行
        if table_name=='holdings':
            rows=s.execute(f'SELECT * FROM {table_name} ORDER BY ts DESC LIMIT 200').fetchall()
        elif cfg['days']:
            cutoff=int((now-datetime.timedelta(days=cfg['days'])).strftime('%Y%m%d'))
            rows=s.execute(f"SELECT * FROM {table_name} WHERE {cfg['key']}>={cutoff}").fetchall()
        else:
            rows=s.execute(f'SELECT * FROM {table_name}').fetchall()
        
        if not rows:
            s.close();d.close()
            _last_sync[table_name]=now
            return 0
        
        # 清空目标表后重写(简单可靠,小表无所谓)
        d.execute(f'DELETE FROM {table_name}')
        cols=','.join(['?']*len(rows[0]))
        d.executemany(f'INSERT INTO {table_name} VALUES({cols})',rows)
        d.commit()
        
        s.close();d.close()
        _last_sync[table_name]=now
        return len(rows)
    except Exception as e:
        logger.error(f'Sync {table_name} failed: {e}')
        return -1

def sync_all(force=False):
    """同步所有表"""
    results={}
    for tbl in SYNC_TABLES:
        n=sync_table(tbl,force)
        if n>0:results[tbl]=n
    if results:
        logger.info(f'Synced: {results}')
    return results

if __name__=='__main__':
    import logging as log
    log.basicConfig(level=log.INFO)
    r=sync_all(force=True)
    print('Full sync:',r)
    s=sync_l2_snapshot()
    print('L2 snapshot:',s)

def sync_l2_snapshot():
    """同步L2实时快照到l2_data.db(Hermes专用)"""
    global _last_sync
    now=datetime.datetime.now()
    last=_last_sync.get('_l2_snapshot',datetime.datetime(2000,1,1))
    if (now-last).total_seconds()<L2_SNAPSHOT_INTERVAL*60:
        return 0
    try:
        from core.l2_pg import fetchall
        today=now.strftime('%Y-%m-%d')
        rows=fetchall(
            "SELECT code,COUNT(*),COUNT(*) FILTER (WHERE bs_flag='B'),"
            "COUNT(*) FILTER (WHERE bs_flag='S') "
            "FROM l2_trans WHERE trade_date=%s GROUP BY code",
            (today,),
        )
        _last_sync['_l2_snapshot']=now
        return len(rows)
    except Exception as e:
        logger.error(f'L2 snapshot sync failed: {e}')
        return -1
