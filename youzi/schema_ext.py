# -*- coding: utf-8 -*-
"""Phase1+ 扩展表 —— 与 db.py 基础表分离，幂等创建。"""
from youzi.db import get_conn

_SCHEMA_EXT = """
-- 全市场日线缓存（回测价格源，tushare 代理拉取）
CREATE TABLE IF NOT EXISTS daily_bars (
    trade_date TEXT NOT NULL,          -- YYYY-MM-DD
    code       TEXT NOT NULL,          -- 6位裸代码
    open REAL, high REAL, low REAL, close REAL,
    pre_close REAL, pct_chg REAL,
    vol REAL,                          -- 手
    amount REAL,                       -- 千元(tushare原始单位)
    PRIMARY KEY (trade_date, code)
);
CREATE INDEX IF NOT EXISTS idx_bars_code ON daily_bars(code, trade_date);

-- 炸板池（limit_list_d type=Z，弱转强战法的"弱"候选）
CREATE TABLE IF NOT EXISTS break_board_history (
    trade_date TEXT NOT NULL,
    code       TEXT NOT NULL,
    name       TEXT,
    pct_chg    REAL,
    open_times INTEGER,
    first_time TEXT,
    theme      TEXT,
    PRIMARY KEY (trade_date, code)
);

-- 竞价博弈因子（每日全市场，ClickHouse level2 竞价快照聚合）
CREATE TABLE IF NOT EXISTS auction_daily (
    trade_date  TEXT NOT NULL,
    code        TEXT NOT NULL,
    pre_close   REAL,
    ind_p_0920  REAL,   -- 9:20(可撤截止)前最后虚拟匹配价
    ind_v_0920  REAL,   -- 同时刻虚拟匹配量(股)
    ind_p_0921  REAL,   -- 9:21(不可撤期)首个虚拟匹配价
    ind_p_last  REAL,   -- 9:25前最后虚拟匹配价
    ind_v_last  REAL,
    open_px     REAL,   -- 9:25 撮合结果
    auc_vol     REAL,   -- 竞价成交量(股)
    gap_pct     REAL,   -- 开盘缺口%
    pull_pct    REAL,   -- (open/ind_p_0920-1)*100, 负值大=9:20后塌价=诱多
    auc_ratio   REAL,   -- 竞价量/昨日总量
    wd_buy      REAL,   -- 竞价期撤买单笔数(沪市有效)
    wd_sell     REAL,
    PRIMARY KEY (trade_date, code)
);

-- 封板质量显微镜（每日涨停池逐票，level2 快照状态机）
CREATE TABLE IF NOT EXISTS board_micro (
    trade_date     TEXT NOT NULL,
    code           TEXT NOT NULL,
    limit_price    REAL,
    first_touch    TEXT,    -- 首次触及涨停价 HH:MM:SS
    first_seal     TEXT,    -- 首次封死
    seal_secs      REAL,    -- 触板→封死耗时(秒)
    sweep_amt_60s  REAL,    -- 封死前60秒吃单金额(元)
    open_cnt       INTEGER, -- 快照级开板段数
    open_total_s   REAL,    -- 开板总时长(秒)
    max_seal_vol   REAL,    -- 封单峰值(股)
    final_seal_vol REAL,    -- 收盘封单(股)
    seal_decay     REAL,    -- 1-final/max（封单衰减率）
    late_reseal    INTEGER, -- 14:30后才回封 1/0
    yiziban        INTEGER, -- 一字板(9:25即封死且全天未开) 1/0
    closed_sealed  INTEGER, -- 收盘仍封死 1/0
    PRIMARY KEY (trade_date, code)
);

-- 战法回测成交记录
CREATE TABLE IF NOT EXISTS tactic_trades (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT,     -- 一次回测一个id
    tactic      TEXT,     -- weak2strong / first_board / leader_2b
    signal_date TEXT,     -- 信号产生日
    code        TEXT, name TEXT,
    entry_date  TEXT, entry_price REAL,
    exit_date   TEXT, exit_price REAL,
    ret_pct     REAL,     -- 扣费后收益%
    exit_reason TEXT,     -- normal / stop / forced
    stage       TEXT,     -- 入场时情绪阶段(门控用的是信号日前一日)
    meta        TEXT      -- json: 因子快照
);
CREATE INDEX IF NOT EXISTS idx_tt_run ON tactic_trades(run_id);
"""


def ensure():
    conn = get_conn()
    conn.executescript(_SCHEMA_EXT)
    conn.commit()
    conn.close()


if __name__ == '__main__':
    ensure()
    print("扩展表已就绪")
