"""
业务领域层 — 持仓聚合、筛选分析、板块轮动

在 database.py（数据存取）和 heartbeat_tasks.py（任务编排）之间
建立业务服务层，让心跳任务从"巨型函数"变为"编排调用"。
"""
from core.domain.portfolio import (
    get_portfolio_summary,
    get_holdings_with_prices,
    check_position_limit,
    record_trade,
)
from core.domain.screening import (
    screen_watchlist_opportunities,
    check_build_signal,
    rank_candidates,
)
from core.domain.sector_tracker import (
    get_sector_map,
    get_sectors,
    get_sector_stocks,
    find_sector_for_stock,
    identify_cycle_phase,
    get_sector_heat_ranking,
    find_stocks_in_same_sector,
    get_sector_summary,
)
from core.domain.main_force_tracker import (
    get_stock_main_force_flow,
    get_watchlist_main_force,
    get_main_force_memory,
    get_sector_main_force_ranking,
    recommend_by_main_force_memory,
)
from core.domain.market_state import (
    detect_market_state,
    should_trade_today,
    get_market_guard_text,
)
