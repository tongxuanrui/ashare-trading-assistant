"""
统一数据库层 — 兼容层

此文件已拆分为 core/db/ 子包，本文件保留向后兼容。
所有旧 import 语句继续有效。

拆分结构:
  core/db/connection.py  - 连接管理、SCHEMA
  core/db/config.py      - 系统配置
  core/db/holdings.py    - 持仓流水
  core/db/watchlist.py   - 监控池
  core/db/news.py        - 新闻存取
  core/db/analysis.py    - 决策/选股/情绪/缓存/预警
"""

# 重新导出所有函数，保持向后兼容
from core.db.connection import (
    get_conn,
    init_db,
    _get_conn,
    _migrate_add_owner_column
)
from core.db.config import (
    delete_config,
    get_all_configs,
    get_config,
    get_config,
    get_param,
    get_params_by_category,
    get_system_flag,
    init_news_push_config,
    set_config,
    set_config,
    set_system_flag,
    update_param
)
from core.db.holdings import (
    add_holding,
    add_trade_summary,
    ensure_db,
    get_all_current_holdings,
    get_current_holdings,
    get_current_holdings_by_sender,
    get_holding_history,
    get_total_pnl,
    get_trade_pnl,
    remove_current_holding,
    upsert_current_holding
)
from core.db.watchlist import (
    add_to_watchlist,
    add_watchlist,
    batch_update_watchlist_cache,
    get_watchlist,
    get_watchlist_codes,
    refresh_watchlist_daily_cache,
    remove_from_watchlist,
    remove_watchlist
)
from core.db.news import (
    get_high_impact_news,
    get_recent_news,
    get_unpushed_news_for_target,
    is_news_pushed_to_target,
    log_news_push,
    query_news,
    save_news_batch
)
from core.db.cache import (
    add_daily_review,
    cache_daily_bars,
    cache_moneyflow_rows,
    get_cache_last_date,
    get_cached_daily,
    get_cached_daily_df,
    get_cached_moneyflow,
    get_daily_review,
    get_daily_smart,
    save_daily_to_cache
)
from core.db.feishu import (
    add_feishu_group,
    delete_feishu_group,
    get_feishu_group,
    get_feishu_groups,
    get_groups_for_push,
    init_feishu_groups,
    update_feishu_group
)

from core.db.analysis import (
    add_decision,
    add_error,
    add_pick,
    add_sentiment,
    add_strategy_perf,
    get_decisions,
    get_error_stats,
    get_errors,
    get_intraday_alerts,
    get_picks,
    get_sentiment,
    get_sentiment_stats,
    get_strategy_hit_rate,
    record_intraday_alert,
    search_decisions,
    search_errors,
    verify_decision
)

# 导出常用变量
from core.db.connection import DB_PATH, D_DRIVE_DB, _get_conn, get_conn
