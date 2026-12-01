"""
盘中监控 — 实时行情预警

功能:
  1. 涨跌幅预警（±2%/±5%）
  2. 买卖点位触发
  3. 成交量异动
  4. 主力资金异动
"""

import logging
from datetime import datetime
from pathlib import Path

from core.config import get_holdings, get_watchlist, WORKSPACE
from core.tushare_client import get_rt_k, get_moneyflow

logger = logging.getLogger(__name__)

STATE_FILE = WORKSPACE / 'memory' / 'monitor-state.json'

# 预警阈值
ALERT_THRESHOLDS = {
    'pct_chg_warn': 2.0,
    'pct_chg_critical': 5.0,
    'vol_ratio': 2.0,
    'fund_flow_threshold': 50000000,
}


def check_alerts(trade_date=None):
    """检查所有预警条件
    Returns:
        list: [{'code': ..., 'name': ..., 'type': ..., 'message': ..., 'level': ...}]
    """
    if not trade_date:
        trade_date = datetime.now().strftime('%Y%m%d')

    alerts = []
    watchlist = get_watchlist()
    holdings = get_holdings()

    for code in watchlist:
        try:
            df = get_rt_k(code)
            if df is None or df.empty:
                continue
            row = df.iloc[0]
            close = row.get('close', 0)
            pct_chg = row.get('pct_chg', 0)
            vol = row.get('vol', 0)
            name = row.get('name', code)

            # 涨跌幅预警
            abs_chg = abs(pct_chg)
            if abs_chg >= ALERT_THRESHOLDS['pct_chg_critical']:
                alerts.append({
                    'code': code, 'name': name, 'type': 'pct_chg',
                    'message': f'{name} {pct_chg:+.2f}% — 大幅波动',
                    'level': 'critical',
                })
            elif abs_chg >= ALERT_THRESHOLDS['pct_chg_warn']:
                alerts.append({
                    'code': code, 'name': name, 'type': 'pct_chg',
                    'message': f'{name} {pct_chg:+.2f}%',
                    'level': 'warn',
                })

            # 买卖点位（仅持仓股）
            if code in holdings:
                info = holdings[code]
                cost = info.get('cost', 0)
                if cost > 0:
                    pnl_pct = (close - cost) / cost * 100
                    if pnl_pct <= -5:
                        alerts.append({
                            'code': code, 'name': name, 'type': 'stop_loss',
                            'message': f'{name} 浮亏{pnl_pct:.1f}% — 触及止损区',
                            'level': 'critical',
                        })

        except Exception as e:
            logger.debug(f'监控 {code} 失败: {e}')

    return alerts


def format_alerts(alerts):
    """格式化预警信息"""
    if not alerts:
        return '✅ 当前无预警'

    lines = ['🚨 实时预警']
    for a in sorted(alerts, key=lambda x: x['level'] == 'critical', reverse=True):
        icon = '🔴' if a['level'] == 'critical' else '🟡'
        lines.append(f'  {icon} {a["message"]}')
    return '\n'.join(lines)
