import sys
import os
import logging

"""
统一数据库层 — 单一 SQLite 替代散落的 JSON/MD/多 DB 文件

所有结构化数据的唯一读写入口。
表结构设计原则: 一张表只存一种实体，外键靠 code+date 自然关联。

改造记录 2026-05-22:
- 修复 facts 表和 facts_fts 虚拟表的定义被截断的问题
- 确保所有触发器和索引都能正常初始化
"""

import sqlite3
import json
import threading
from pathlib import Path
from datetime import datetime, date
from contextlib import contextmanager

logger = logging.getLogger('core.db.connection')

WORKSPACE = Path(__file__).parent.parent.resolve()

# 数据库路径配置 - 优先使用 D 盘数据目录
D_DRIVE_DB = Path('./data/openclaw.db')
FALLBACK_DB = WORKSPACE / 'data' / 'openclaw.db'
SQLITE_RETIRED = os.getenv("OPENCLAW_SQLITE_RETIRED", "1").strip().lower() not in {
    "0", "false", "no",
}

_DB_INITIALIZED = False
_DB_WARNING_LOGGED = False

if SQLITE_RETIRED:
    DB_PATH = D_DRIVE_DB
    _DB_INITIALIZED = False
    logger.warning(
        "Legacy openclaw.db is retired; PostgreSQL is the production source"
    )
elif D_DRIVE_DB.exists():
    DB_PATH = D_DRIVE_DB
    _DB_INITIALIZED = True
else:
    DB_PATH = FALLBACK_DB
    # 严重告警：D盘主数据库不可用
    if not _DB_WARNING_LOGGED:
        msg = (
            f"[CRITICAL] D盘主数据库不可用！./data/openclaw.db 不存在。"
            f"已回退到 {DB_PATH}。"
            f"如果E盘DB为空或过期，所有持仓/监控/配置查询将返回空结果！"
        )
        logger.critical(msg)
        print(msg, file=sys.stderr)
        _DB_WARNING_LOGGED = True

# 额外检查：如果连接到的是空文件（0字节），说明是无效回退
if not SQLITE_RETIRED and DB_PATH.is_file() and DB_PATH.stat().st_size == 0:
    logger.critical(f"[CRITICAL] 数据库文件 {DB_PATH} 大小为0字节！所有查询将失败！")
    print(f"[CRITICAL] 数据库文件 {DB_PATH} 大小为0字节！", file=sys.stderr)

if not SQLITE_RETIRED and D_DRIVE_DB.is_file():
    db_size_mb = D_DRIVE_DB.stat().st_size / (1024 * 1024)
    logger.info(f"数据库已连接: {D_DRIVE_DB} ({db_size_mb:.0f} MB)")

_local = threading.local()


def _get_conn():
    if SQLITE_RETIRED:
        raise RuntimeError(
            "legacy openclaw.db is retired; use PostgreSQL business_store/l2_pg"
        )
    if not hasattr(_local, 'conn') or _local.conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn = conn
    return _local.conn


@contextmanager
def get_conn():
    conn = _get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db():
    """创建全部表结构（幂等）+ 执行迁移"""
    with get_conn() as conn:
        conn.executescript(_SCHEMA)
        _migrate_add_owner_column(conn)
        _migrate_add_enhanced_fields(conn)
        _init_facts_fts(conn)

def _migrate_add_owner_column(conn):
    """迁移：为holdings表添加owner列（如果不存在）"""
    try:
        cursor = conn.execute("PRAGMA table_info(holdings)")
        columns = [row[1] for row in cursor.fetchall()]
        if 'owner' not in columns:
            conn.execute("ALTER TABLE holdings ADD COLUMN owner TEXT DEFAULT 'default'")
            conn.commit()
            print("[database] 迁移完成：为holdings表添加owner列")
    except Exception as e:
        print(f"[database] 迁移检查失败（可能表不存在）: {e}")


def _migrate_add_enhanced_fields(conn):
    """迁移：为holdings表添加增强字段（批次/止损/止盈/周期/目标价）"""
    try:
        cursor = conn.execute("PRAGMA table_info(holdings)")
        columns = [row[1] for row in cursor.fetchall()]
        
        new_fields = [
            ('batch_id', 'TEXT'),
            ('stop_loss', 'REAL'),
            ('take_profit', 'REAL'),
            ('cycle', "TEXT DEFAULT 'swing'"),
            ('target_price', 'REAL'),
        ]
        
        for col_name, col_type in new_fields:
            if col_name not in columns:
                conn.execute(f"ALTER TABLE holdings ADD COLUMN {col_name} {col_type}")
                print(f"[database] 迁移完成：为holdings表添加{col_name}列")
        
        conn.commit()
    except Exception as e:
        print(f"[database] 增强字段迁移失败: {e}")


def _init_facts_fts(conn):
    """初始化 facts FTS5 全文检索（幂等）"""
    try:
        conn.execute('''
            CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
                entity_type, entity_id, fact_type, fact_value,
                content='facts',
                content_rowid='id'
            )
        ''')
        # 触发器：自动更新FTS索引
        conn.execute('''
            CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
                INSERT INTO facts_fts(rowid, entity_type, entity_id, fact_type, fact_value)
                VALUES (new.id, new.entity_type, new.entity_id, new.fact_type, new.fact_value);
            END
        ''')
        conn.execute('''
            CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
                INSERT INTO facts_fts(facts_fts, rowid, entity_type, entity_id, fact_type, fact_value)
                VALUES ('delete', old.id, old.entity_type, old.entity_id, old.fact_type, old.fact_value);
            END
        ''')
        conn.execute('''
            CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE ON facts BEGIN
                INSERT INTO facts_fts(facts_fts, rowid, entity_type, entity_id, fact_type, fact_value)
                VALUES ('delete', old.id, old.entity_type, old.entity_id, old.fact_type, old.fact_value);
                INSERT INTO facts_fts(rowid, entity_type, entity_id, fact_type, fact_value)
                VALUES (new.id, new.entity_type, new.entity_id, new.fact_type, new.fact_value);
            END
        ''')
        conn.commit()
    except Exception as e:
        logger.warning(f"facts FTS初始化失败: {e}")


def get_config(key: str, default: str = None) -> str:
    """从数据库获取配置值"""
    try:
        from core.business_config import get_raw
        return get_raw(key, default)
    except Exception as e:
        print(f"[database] 获取配置失败 {key}: {e}")
        return default


def set_config(key: str, value: str, description: str = None) -> bool:
    """设置数据库配置值"""
    try:
        from core.business_config import set as set_business_config
        set_business_config(key, value, description)
        return True
    except Exception as e:
        print(f"[database] 设置配置失败 {key}: {e}")
        return False


# ────────────────────────── Schema ──────────────────────────

_SCHEMA = """
-- 监控池（股票池）
CREATE TABLE IF NOT EXISTS watchlist (
    code        TEXT    PRIMARY KEY,
    name        TEXT,
    pool_type   TEXT    DEFAULT 'monitor',  -- monitor / hold / candidate
    added_date  TEXT    DEFAULT (date('now')),
    is_active   INTEGER DEFAULT 1
);

-- 当前持仓快照（便于快速查询）
CREATE TABLE IF NOT EXISTS current_holdings (
    code        TEXT    PRIMARY KEY,
    name        TEXT,
    shares      INTEGER DEFAULT 0,
    cost_price  REAL,
    stop_loss   REAL,
    add_pos     REAL,
    reduce_pos  REAL,
    updated_at  TEXT    DEFAULT (datetime('now','localtime'))
);

-- 持仓变动流水（唯一持仓真实来源）
CREATE TABLE IF NOT EXISTS holdings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    code        TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    action      TEXT    NOT NULL,       -- buy / sell / update
    quantity    INTEGER NOT NULL,
    price       REAL    NOT NULL,
    cost_price  REAL,
    reason      TEXT,
    total_after INTEGER,                -- 变动后总持仓量
    owner       TEXT    DEFAULT 'default',  -- 持仓人标识
    batch_id    TEXT,                    -- 建仓批次ID，同批次买卖可关联
    stop_loss   REAL,                    -- 止损价位
    take_profit REAL,                    -- 止盈价位
    cycle       TEXT    DEFAULT 'swing', -- 持仓周期: intraday/swing/position
    target_price REAL                    -- 目标价位
);

-- 分析建议决策日志
CREATE TABLE IF NOT EXISTS decisions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    code        TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    action      TEXT    NOT NULL,       -- buy / sell / hold / watch
    price       REAL,
    score       REAL,
    reason      TEXT,
    strategy    TEXT,
    verified    INTEGER DEFAULT 0,
    result_1d   REAL,
    result_3d   REAL,
    result_5d   REAL,
    result_pnl  REAL,
    error_type  TEXT
);

-- 每日市场情绪快照
CREATE TABLE IF NOT EXISTS daily_sentiment (
    date        TEXT    PRIMARY KEY,
    score       INTEGER,
    level       TEXT,
    up_count    INTEGER,
    down_count  INTEGER,
    limit_up    INTEGER,
    limit_down  INTEGER,
    main_flow   REAL,
    north_flow  REAL,
    raw_json    TEXT
);

-- 选股命中记录
CREATE TABLE IF NOT EXISTS stock_picks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT    NOT NULL,
    code        TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    strategy    TEXT    NOT NULL,
    score       REAL,
    pct_chg     REAL,
    result_1d   REAL,
    result_3d   REAL,
    result_5d   REAL
);

-- 错误反思日志
CREATE TABLE IF NOT EXISTS error_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    date        TEXT,
    error_type  TEXT    NOT NULL,       -- timing / emotion / position / analysis
    stock_code  TEXT,
    stock_name  TEXT,
    description TEXT,
    lesson      TEXT,
    fixed       INTEGER DEFAULT 0,
    fix_action  TEXT
);

-- 策略历史表现
CREATE TABLE IF NOT EXISTS strategy_perf (
    date        TEXT    NOT NULL,
    strategy    TEXT    NOT NULL,
    picks_count INTEGER,
    hit_count   INTEGER,
    avg_return  REAL,
    PRIMARY KEY (date, strategy)
);

-- 交易汇总统计（按股票粒度）
CREATE TABLE IF NOT EXISTS trade_summary (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    buy_date    TEXT,
    sell_date   TEXT,
    buy_price   REAL,
    sell_price  REAL,
    quantity    INTEGER,
    pnl         REAL,
    pnl_pct     REAL,
    notes       TEXT
);

-- 日线历史数据缓存（股票池专用）
CREATE TABLE IF NOT EXISTS cache_daily (
    code        TEXT    NOT NULL,
    trade_date  TEXT    NOT NULL,
    open        REAL,
    high        REAL,
    low         REAL,
    close       REAL,
    pre_close   REAL,
    change      REAL,
    pct_chg     REAL,
    vol         REAL,
    amount      REAL,
    updated_at  TEXT    DEFAULT (datetime('now','localtime')),
    PRIMARY KEY (code, trade_date)
);

-- 资金流向数据缓存
CREATE TABLE IF NOT EXISTS cache_moneyflow (
    code        TEXT    NOT NULL,
    trade_date  TEXT    NOT NULL,
    buy_sm_vol  REAL,
    buy_sm_amount REAL,
    sell_sm_vol REAL,
    sell_sm_amount REAL,
    buy_md_vol  REAL,
    buy_md_amount REAL,
    sell_md_vol REAL,
    sell_md_amount REAL,
    buy_lg_vol  REAL,
    buy_lg_amount REAL,
    sell_lg_vol REAL,
    sell_lg_amount REAL,
    buy_elg_vol REAL,
    buy_elg_amount REAL,
    sell_elg_vol REAL,
    sell_elg_amount REAL,
    net_mf_vol  REAL,
    net_mf_amount REAL,
    updated_at  TEXT    DEFAULT (datetime('now','localtime')),
    PRIMARY KEY (code, trade_date)
);

-- 股票基本信息缓存
CREATE TABLE IF NOT EXISTS cache_stock_basic (
    code        TEXT    PRIMARY KEY,
    name        TEXT,
    industry    TEXT,
    market      TEXT,
    list_date   TEXT,
    updated_at  TEXT    DEFAULT (datetime('now','localtime'))
);

-- 系统配置表（替代INI文件）
CREATE TABLE IF NOT EXISTS system_config (
    key         TEXT    PRIMARY KEY,
    value       TEXT    NOT NULL,
    description TEXT,
    updated_at  TEXT    DEFAULT (datetime('now','localtime'))
);

-- 新闻推送记录表（防止重复推送）
CREATE TABLE IF NOT EXISTS news_push_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    news_id     INTEGER NOT NULL,
    target_id   TEXT    NOT NULL,       -- 推送目标ID (群/用户)
    target_type TEXT    DEFAULT 'group', -- group / user
    pushed_at   TEXT    DEFAULT (datetime('now','localtime')),
    success     INTEGER DEFAULT 0,       -- 1=成功, 0=失败
    error_msg   TEXT,
    UNIQUE(news_id, target_id)           -- 同一新闻同一目标只推送一次
);

CREATE INDEX IF NOT EXISTS idx_news_push_log_news_id ON news_push_log(news_id);
CREATE INDEX IF NOT EXISTS idx_news_push_log_target ON news_push_log(target_id, pushed_at);

-- 飞书群组配置表（多群推送）
CREATE TABLE IF NOT EXISTS feishu_groups (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    group_key   TEXT    NOT NULL UNIQUE,    -- 群组标识 (如: default, caizhaojinbao)
    name        TEXT    NOT NULL,           -- 群组显示名称
    webhook     TEXT    NOT NULL,           -- webhook URL
    chat_id     TEXT,                       -- 飞书 chat_id (可选)
    is_active   INTEGER DEFAULT 1,          -- 1=启用, 0=禁用
    push_types  TEXT,                       -- 推送类型 (JSON数组: ["alert", "summary", "news"])
    created_at  TEXT    DEFAULT (datetime('now','localtime')),
    updated_at  TEXT    DEFAULT (datetime('now','localtime'))
);

CREATE INDEX IF NOT EXISTS idx_feishu_groups_key ON feishu_groups(group_key);
CREATE INDEX IF NOT EXISTS idx_feishu_groups_active ON feishu_groups(is_active);

-- 新闻资讯表（主表）
CREATE TABLE IF NOT EXISTS news_feed (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT    NOT NULL,
    content     TEXT,
    source      TEXT,                       -- 新闻来源
    source_id   TEXT    UNIQUE,             -- 来源唯一标识（用于去重）
    url         TEXT,                       -- 原文链接
    publish_time TEXT,                      -- 发布时间
    impact_score INTEGER DEFAULT 0,         -- 影响力评分 0-100
    impact_level TEXT,                      -- high/medium/low
    sentiment   TEXT    DEFAULT 'neutral',  -- positive/negative/neutral
    related_stocks TEXT,                    -- 关联股票代码，逗号分隔
    is_pushed   INTEGER DEFAULT 0,          -- 是否已推送
    created_at  TEXT    DEFAULT (datetime('now','localtime')),
    updated_at  TEXT    DEFAULT (datetime('now','localtime'))
);

CREATE INDEX IF NOT EXISTS idx_news_feed_time ON news_feed(publish_time);
CREATE INDEX IF NOT EXISTS idx_news_feed_score ON news_feed(impact_score);
CREATE INDEX IF NOT EXISTS idx_news_feed_pushed ON news_feed(is_pushed);
CREATE INDEX IF NOT EXISTS idx_news_feed_source ON news_feed(source_id);

-- 注意: FTS5 对中文支持不佳 (SQLite unicode61 tokenizer 无法正确分词中文)
-- 搜索功能已改用 LIKE 查询，对小数据集足够高效

-- facts (migrated from external module)
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL,  -- stock/sector/event/date/agent
    entity_id TEXT NOT NULL,    -- 实体ID
    fact_type TEXT NOT NULL,    -- 事实类型
    fact_value TEXT NOT NULL,   -- 事实值
    confidence REAL DEFAULT 1.0, -- 置信度
    source TEXT,                -- 来源
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(entity_type, entity_id, fact_type)
);

-- heartbeat_history (migrated from external module)
CREATE TABLE IF NOT EXISTS heartbeat_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_name TEXT NOT NULL,
    started_at TEXT DEFAULT (datetime('now','localtime')),
    ended_at TEXT,
    status TEXT,  -- pending/running/success/failed/skipped
    duration_ms INTEGER,
    result TEXT,
    error TEXT,
    metadata TEXT  -- JSON格式额外信息
);

-- heartbeat_state (migrated from external module)
CREATE TABLE IF NOT EXISTS heartbeat_state (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT DEFAULT (datetime('now','localtime'))
);

-- heartbeat_tasks (migrated from external module)
CREATE TABLE IF NOT EXISTS heartbeat_tasks (
    name TEXT PRIMARY KEY,
    interval_minutes INTEGER DEFAULT 15,
    priority INTEGER DEFAULT 100,
    enabled INTEGER DEFAULT 1,
    created_at TEXT DEFAULT (datetime('now','localtime')),
    updated_at TEXT DEFAULT (datetime('now','localtime'))
);

-- message_queue (migrated from external module)
CREATE TABLE IF NOT EXISTS message_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    processed_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending',  -- pending / processing / sent / failed
    
    -- 消息内容
    msg_type TEXT NOT NULL,  -- news / alert / report
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    
    -- 元数据
    source TEXT,
    impact_score INTEGER,
    related_stocks TEXT,  -- JSON array
    extra_data TEXT,  -- JSON object
    
    -- 处理信息
    error_msg TEXT,
    retry_count INTEGER DEFAULT 0
);

-- news_records (migrated from external module)
CREATE TABLE IF NOT EXISTS news_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,  -- cls, eastmoney, ths
    source_id TEXT UNIQUE,  -- 源站唯一ID，防重复
    title TEXT NOT NULL,
    content TEXT,
    url TEXT,
    publish_time TEXT,  -- 新闻发布时间
    crawl_time TEXT DEFAULT (datetime('now','localtime')),
    impact_score INTEGER DEFAULT 0,
    sentiment TEXT DEFAULT 'neutral',  -- positive/negative/neutral
    category TEXT,  -- policy/industry/company/market
    related_stocks TEXT,  -- JSON ["600010", "002261"]
    related_sectors TEXT,  -- JSON ["AI算力", "固态电池"]
    keywords TEXT,  -- JSON
    is_pushed INTEGER DEFAULT 0,
    push_time TEXT,
    
    -- 验证字段
    verified INTEGER DEFAULT 0,
    sector_performance_1h TEXT,  -- JSON {"AI算力": {"change": 2.5, "leading": "拓维信息"}}
    sector_performance_1d TEXT,
    stock_performance_1h TEXT,  -- JSON {"600010": {"change": 1.2, "volume_ratio": 1.5}}
    stock_performance_1d TEXT,
    prediction_accuracy REAL,  -- 0-1
    
    -- 反馈
    feedback_score INTEGER,  -- 1-5星
    feedback_note TEXT,
    
    -- 索引
    UNIQUE(source, source_id)
);

-- news_sector_impact (migrated from external module)
CREATE TABLE IF NOT EXISTS news_sector_impact (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    news_id INTEGER NOT NULL,
    sector_name TEXT NOT NULL,
    time_frame TEXT NOT NULL,  -- 1h, 1d, 3d
    sector_change REAL,  -- 板块涨跌幅
    leading_stock TEXT,  -- 领涨股
    leading_change REAL,  -- 领涨股涨幅
    correlation_score REAL,  -- 关联度评分 0-1
    FOREIGN KEY (news_id) REFERENCES news_records(id)
);

-- push_channels (migrated from external module)
CREATE TABLE IF NOT EXISTS push_channels (
    channel_type TEXT PRIMARY KEY,
    name TEXT,
    config TEXT,  -- JSON
    enabled INTEGER DEFAULT 1,
    is_default INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now','localtime')),
    updated_at TEXT DEFAULT (datetime('now','localtime'))
);

-- push_history (migrated from external module)
CREATE TABLE IF NOT EXISTS push_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_type TEXT,
    msg_type TEXT,
    title TEXT,
    content_preview TEXT,
    success INTEGER,
    error TEXT,
    sent_at TEXT DEFAULT (datetime('now','localtime'))
);

-- scoring_adjustments (migrated from external module)
CREATE TABLE IF NOT EXISTS scoring_adjustments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    adjust_date TEXT DEFAULT (datetime('now','localtime')),
    reason TEXT,
    old_params TEXT,  -- JSON
    new_params TEXT,  -- JSON
    triggered_by TEXT,  -- 触发原因: manual/auto/analysis
    performance_improvement REAL  -- 改进幅度
);

"""
