"""
定时推送配置 — 唯一配置源
"""

# 推送目标：测试群
# Webhook只存在于OpenClaw-Supervisor服务环境；业务模块不得读取。
FEISHU_WEBHOOK = ""

# 日志
LOG_FILE = "./logs/scheduled_push.log"

# 时间窗口定义 (start_hour, start_min) -> (end_hour, end_min)
TIME_WINDOWS = {
    "all_day":    ((6, 0), (23, 0)),
    "premarket":  ((8, 0), (9, 25)),
    "trading":    ((9, 25), (15, 0)),
    "post_close": ((15, 30), (16, 0)),
}

# 任务调度表
TASKS = [
    {
        "name": "news_crawl",
        "handler": "core.heartbeat_tasks.task_news_crawl",
        "interval": 1800,
        "window": "all_day",
        "trade_day_only": False,
        "once_daily": False,
    },

    {
        "name": "premarket_adaptive",
        "handler": "core.heartbeat_tasks_market.task_premarket_adaptive_briefing",
        "interval": 300,
        "window": "premarket",
        "trade_day_only": True,
        "once_daily": True,
    },
    {
        "name": "market_monitor",
        "handler": "core.heartbeat_tasks.task_market_monitor",
        "interval": 900,
        "window": "trading",
        "trade_day_only": True,
        "once_daily": False,
    },
    {
        "name": "news_analysis_push",
        "handler": "core.heartbeat_tasks.task_news_analysis_push",
        "interval": 300,
        "window": "trading",
        "trade_day_only": True,
        "once_daily": False,
    },
    {
        "name": "intraday_market_check",
        "handler": "core.heartbeat_tasks_market.task_intraday_market_check",
        "interval": 900,
        "window": "trading",
        "trade_day_only": True,
        "once_daily": False,
    },

    {
        "name": "stock_picking",
        "handler": "core.heartbeat_tasks.task_stock_picking",
        "interval": 300,
        "window": "post_close",
        "trade_day_only": True,
        "once_daily": True,
    },
    {
        "name": "daily_news_report",
        "handler": "core.integrity_tasks.task_daily_news_report",
        "interval": 300,
        "window": "post_close",
        "trade_day_only": True,
        "once_daily": True,
    },
]
