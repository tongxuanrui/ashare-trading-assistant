-- 情绪分析相关表结构
-- 执行此 SQL 创建必要的表

-- 新闻情绪分析表
CREATE TABLE IF NOT EXISTS news_emotion (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    news_id INTEGER NOT NULL,
    emotion_score INTEGER,           -- 情绪分数 0-100
    emotion_label TEXT,              -- 情绪标签
    confidence REAL,                 -- 置信度 0-1
    keywords TEXT,                   -- 关键词 JSON 数组
    sentiment TEXT,                  -- positive/negative/neutral
    analyzed_at TEXT,                -- 分析时间
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (news_id) REFERENCES news_feed(id),
    UNIQUE(news_id)
);

-- 市场情绪汇总表（历史记录）
CREATE TABLE IF NOT EXISTS market_emotion_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market_emotion INTEGER,          -- 整体情绪指数
    emotion_label TEXT,              -- 情绪标签
    emotion_trend TEXT,              -- up/down/flat
    sentiment_distribution TEXT,     -- JSON 格式
    extreme_signal TEXT,             -- panic/greed/null
    news_count INTEGER,              -- 统计的新闻数量
    recorded_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- 个股情绪表
CREATE TABLE IF NOT EXISTS stock_emotion (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,            -- 股票代码
    emotion_score INTEGER,           -- 情绪分数
    emotion_label TEXT,              -- 情绪标签
    news_count INTEGER,              -- 相关新闻数
    confidence REAL,                 -- 置信度
    time_window TEXT,                -- 时间窗口
    recorded_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(symbol, recorded_at)
);

-- 创建索引
CREATE INDEX IF NOT EXISTS idx_news_emotion_news_id ON news_emotion(news_id);
CREATE INDEX IF NOT EXISTS idx_news_emotion_analyzed_at ON news_emotion(analyzed_at);
CREATE INDEX IF NOT EXISTS idx_market_emotion_recorded_at ON market_emotion_history(recorded_at);
CREATE INDEX IF NOT EXISTS idx_stock_emotion_symbol ON stock_emotion(symbol);
CREATE INDEX IF NOT EXISTS idx_stock_emotion_recorded_at ON stock_emotion(recorded_at);