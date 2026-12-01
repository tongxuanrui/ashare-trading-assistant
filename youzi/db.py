# -*- coding: utf-8 -*-
"""youzi 独立数据库层 —— 自己的 youzi.db + 只读访问主库。绝不写主库。"""
import os
import sqlite3
from contextlib import contextmanager
from youzi.config import YOUZI_DB_PATH, MAIN_DB_PATH

_SCHEMA = """
-- ① 情绪周期日表（每日一行的市场情绪温度计）
CREATE TABLE IF NOT EXISTS emotion_cycle_daily (
    trade_date        TEXT PRIMARY KEY,
    limit_up_count    INTEGER,   -- 涨停家数
    limit_down_count  INTEGER,   -- 跌停家数
    max_height        INTEGER,   -- 最高连板高度
    conn_board_count  INTEGER,   -- 连板(>=2板)家数
    first_board_count INTEGER,   -- 首板家数
    promotion_rate    REAL,      -- 晋级率（昨涨停今仍涨停占比）
    break_rate        REAL,      -- 炸板率
    money_effect      REAL,      -- 赚钱效应（昨涨停票今日平均涨幅）
    red_ratio         REAL,      -- 红盘率（可选）
    stage             TEXT,      -- 冰点/启动/发酵/高潮/退潮/震荡
    reasons           TEXT,      -- 判定推理链（白盒）
    created_at        TEXT DEFAULT (datetime('now','localtime'))
);

-- ② 涨停板历史库（每只每次涨停 + 次日表现，用于溢价统计模型）
CREATE TABLE IF NOT EXISTS limit_up_history (
    trade_date     TEXT NOT NULL,
    code           TEXT NOT NULL,
    name           TEXT,
    board_num      INTEGER,      -- 第几板(连板数)
    seal_amount    REAL,         -- 封单金额
    first_time     TEXT,         -- 首次封板时间
    open_times     INTEGER,      -- 开板次数
    theme          TEXT,         -- 题材
    pct_chg        REAL,         -- 当日涨幅
    next_day_open  REAL,         -- 次日开盘溢价(%)
    next_day_high  REAL,         -- 次日最高溢价(%)
    next_day_close REAL,         -- 次日收盘溢价(%)
    promoted       INTEGER,      -- 次日是否再涨停 1/0
    PRIMARY KEY (trade_date, code)
);
CREATE INDEX IF NOT EXISTS idx_luh_date ON limit_up_history(trade_date);
CREATE INDEX IF NOT EXISTS idx_luh_board ON limit_up_history(board_num);

-- ③ 龙虎榜席位库（游资席位跟踪）
CREATE TABLE IF NOT EXISTS lhb_seats (
    trade_date  TEXT NOT NULL,
    code        TEXT NOT NULL,
    name        TEXT,
    seat_name   TEXT NOT NULL,
    seat_tag    TEXT,            -- 游资标签：赵老哥系/机构/北向/其他
    buy_amount  REAL,
    sell_amount REAL,
    net_amount  REAL,
    PRIMARY KEY (trade_date, code, seat_name)
);
CREATE INDEX IF NOT EXISTS idx_lhb_tag ON lhb_seats(seat_tag);

-- ④ 龙头快照（每日每题材的卡位排名）
CREATE TABLE IF NOT EXISTS leader_snapshot (
    trade_date  TEXT NOT NULL,
    theme       TEXT NOT NULL,
    code        TEXT NOT NULL,
    name        TEXT,
    leader_rank INTEGER,         -- 题材内排名 1=龙一
    board_num   INTEGER,
    seal_amount REAL,
    score       REAL,            -- 卡位综合分
    PRIMARY KEY (trade_date, theme, code)
);

-- ⑤ 影子交易日志（影子模式核心：只记录"会怎么做"，不实盘）
CREATE TABLE IF NOT EXISTS shadow_signals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT DEFAULT (datetime('now','localtime')),
    trade_date    TEXT NOT NULL,
    code          TEXT NOT NULL,
    name          TEXT,
    action        TEXT,          -- watch/low_suck/relay_buy/avoid
    reason        TEXT,
    emotion_stage TEXT,          -- 当时情绪阶段
    leader_rank   INTEGER,       -- 龙头地位
    entry_price   REAL,          -- 假设进场价
    next_day_return REAL,        -- 回填：次日收益(%)
    hit           INTEGER        -- 回填：是否盈利 1/0
);
CREATE INDEX IF NOT EXISTS idx_shadow_date ON shadow_signals(trade_date);
"""


def get_conn():
    """youzi.db 写连接（WAL）。"""
    os.makedirs(os.path.dirname(YOUZI_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(YOUZI_DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    """创建 youzi.db 全部表（幂等）。"""
    conn = get_conn()
    conn.executescript(_SCHEMA)
    conn.commit()
    conn.close()
    return YOUZI_DB_PATH


@contextmanager
def main_ro():
    """只读访问主库 openclaw.db —— 绝不写。用于读 L2/持仓等。"""
    conn = sqlite3.connect(f"file:{MAIN_DB_PATH}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


if __name__ == '__main__':
    print("youzi.db 初始化:", init_db())
