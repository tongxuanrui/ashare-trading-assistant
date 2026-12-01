"""
收盘复盘 — 全日总结

功能:
  1. 持仓盈亏汇总
  2. 今日选股回顾
  3. 策略表现简析
  4. 明日关注
"""

import logging
from datetime import datetime
from pathlib import Path

from core.config import get_holdings, get_watchlist, WORKSPACE
from core.tushare_client import get_daily

logger = logging.getLogger(__name__)


def generate_close_summary(trade_date=None):
    """生成收盘复盘"""
    if not trade_date:
        trade_date = datetime.now().strftime('%Y%m%d')

    lines = []
    lines.append(f'📊 收盘复盘 | {trade_date}')
    lines.append('=' * 50)

    # 1. 持仓盈亏
    holdings = get_holdings()
    total_pnl = 0
    if holdings:
        lines.append('')
        lines.append('💰 持仓盈亏')
        for code, info in holdings.items():
            try:
                df = get_daily(code, trade_date=trade_date)
                if df.empty:
                    continue
                r = df.iloc[0]
                cost = info.get('cost', 0)
                shares = info.get('shares', 0)
                if cost > 0 and shares > 0:
                    day_pnl = r['pct_chg'] / 100 * cost * shares
                    total_pnl += day_pnl
                    float_pnl = (r['close'] - cost) * shares
                    lines.append(
                        f'  {code}: {r["close"]:.2f} ({r["pct_chg"]:+.2f}%) '
                        f'| 今日{day_pnl:+.0f}元 | 浮盈{float_pnl:+.0f}元'
                    )
            except Exception:
                pass
        lines.append(f'  📈 今日合计: {total_pnl:+.0f}元')

    # 2. 监控池表现
    watchlist = get_watchlist()
    holding_codes = set(holdings.keys())
    monitor_only = [c for c in watchlist if c not in holding_codes]

    if monitor_only:
        lines.append('')
        lines.append('👁️ 监控池收盘')
        for code in monitor_only:
            try:
                df = get_daily(code, trade_date=trade_date)
                if df.empty:
                    continue
                r = df.iloc[0]
                lines.append(f'  {code}: {r["close"]:.2f} ({r["pct_chg"]:+.2f}%)')
            except Exception:
                pass

    # 3. 大盘收盘
    lines.append('')
    lines.append('🏛️ 大盘收盘')
    for idx_code, idx_name in [('000001.SH', '上证'), ('399001.SZ', '深证'), ('399006.SZ', '创业板')]:
        try:
            df = get_daily(idx_code, trade_date=trade_date)
            if not df.empty:
                r = df.iloc[0]
                lines.append(f'  {idx_name}: {r["close"]:.2f} ({r["pct_chg"]:+.2f}%)')
        except Exception:
            pass

    lines.append('')
    lines.append(f'生成时间: {datetime.now().strftime("%H:%M:%S")}')

    # 保存
    output_dir = WORKSPACE / 'memory'
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f'{trade_date}-close-summary.md'
    output_file.write_text('\n'.join(lines), encoding='utf-8')
    logger.info(f'收盘复盘已保存: {output_file}')

    return '\n'.join(lines)
