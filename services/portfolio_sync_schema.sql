-- 持仓同步模块数据库表结构
-- 执行此SQL创建必要的表

-- 当前持仓表（实时状态）
CREATE TABLE IF NOT EXISTS current_holdings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,              -- 股票代码，如 600010.SH
    name TEXT,                       -- 股票名称
    quantity INTEGER NOT NULL,       -- 持仓数量
    cost_price REAL NOT NULL,        -- 成本价
    current_price REAL,              -- 当前价（可选）
    market_value REAL,               -- 市值
    owner TEXT DEFAULT 'default',    -- 持仓所有者
    created_at TEXT,                 -- 创建时间
    updated_at TEXT,                 -- 更新时间
    UNIQUE(code, owner)
);

-- 交易记录表（历史交易）
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,              -- 股票代码
    name TEXT,                       -- 股票名称
    trade_type TEXT NOT NULL,        -- 交易类型: BUY/SELL/ADD/REDUCE
    quantity INTEGER NOT NULL,       -- 交易数量
    price REAL NOT NULL,             -- 成交价格
    amount REAL,                     -- 成交金额
    trade_date TEXT,                 -- 交易日期
    owner TEXT DEFAULT 'default',    -- 交易者
    created_at TEXT,                 -- 记录时间
    notes TEXT                       -- 备注
);

-- 持仓历史快照表（每日收盘后记录）
CREATE TABLE IF NOT EXISTS holdings_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    quantity INTEGER,
    cost_price REAL,
    close_price REAL,                -- 当日收盘价
    market_value REAL,
    pnl_amount REAL,                 -- 当日盈亏
    pnl_pct REAL,                    -- 当日盈亏比例
    snapshot_date TEXT,              -- 快照日期
    owner TEXT DEFAULT 'default',
    created_at TEXT
);

-- 创建索引
CREATE INDEX IF NOT EXISTS idx_current_holdings_code ON current_holdings(code);
CREATE INDEX IF NOT EXISTS idx_current_holdings_owner ON current_holdings(owner);
CREATE INDEX IF NOT EXISTS idx_trades_code ON trades(code);
CREATE INDEX IF NOT EXISTS idx_trades_date ON trades(trade_date);
CREATE INDEX IF NOT EXISTS idx_trades_type ON trades(trade_type);
CREATE INDEX IF NOT EXISTS idx_holdings_history_date ON holdings_history(snapshot_date);
CREATE INDEX IF NOT EXISTS idx_holdings_history_code ON holdings_history(code);
