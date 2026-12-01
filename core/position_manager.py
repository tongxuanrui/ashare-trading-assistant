import os
import sys


"""
仓位管理引擎 — 动态仓位计算与组合风险控制

核心能力：
1. 凯利公式仓位计算 — 基于胜率和盈亏比的最优仓位
2. ATR 仓位法 — 基于波动率的仓位上限
3. 组合相关性检查 — 避免过度集中于同一板块
4. 最大回撤控制 — 组合级回撤预警与减仓建议
5. 总仓位上限 — 根据市场情绪动态调整总仓位

所有数据来源于 Tushare API，不编造参数。
"""

import logging
import math
import re
import json
from datetime import datetime, timedelta
from collections import defaultdict
from typing import List, Dict, Optional, NamedTuple
from dataclasses import dataclass

import numpy as np
import pandas as pd

from core.tushare_client import ts_call, get_daily
from core.data_validator import require_real_data, stamp_output, mark_unavailable, DataSource
from core.database import get_conn

logger = logging.getLogger(__name__)

# ────────────────────────── 配置常量 ──────────────────────────

# 单笔最大仓位占总资金比例
MAX_SINGLE_POSITION_PCT = 30
# 同一板块最大仓位占比
MAX_SECTOR_EXPOSURE_PCT = 50
# 最大回撤警报线
MAX_DRAWDOWN_ALERT = 10  # %
# 最大回撤熔断线
MAX_DRAWDOWN_CIRCUIT = 15  # %
# 凯利公式安全系数（取半凯利）
KELLY_SAFETY = 0.5


# ────────────────────────── 凯利公式仓位 ──────────────────────────

def kelly_position(win_rate, profit_loss_ratio, safety_factor=KELLY_SAFETY):
    """凯利公式仓位计算

    f* = (p * b - q) / b
    其中 p=胜率, q=1-p, b=盈亏比

    为安全起见，实际使用半凯利。

    Args:
        win_rate: 历史胜率 (0-1)
        profit_loss_ratio: 平均盈利/平均亏损
        safety_factor: 安全系数，默认0.5（半凯利）

    Returns:
        dict: 建议仓位比例和计算细节
    """
    if win_rate <= 0 or win_rate >= 1:
        return {'position_pct': 0, 'reason': f'胜率异常: {win_rate}'}
    if profit_loss_ratio <= 0:
        return {'position_pct': 0, 'reason': f'盈亏比异常: {profit_loss_ratio}'}

    p = win_rate
    q = 1 - p
    b = profit_loss_ratio

    kelly_f = (p * b - q) / b
    if kelly_f <= 0:
        return {
            'position_pct': 0,
            'kelly_raw': round(kelly_f * 100, 1),
            'reason': '凯利值为负，该策略期望为负，不建议入场',
        }

    actual_f = kelly_f * safety_factor
    position_pct = min(round(actual_f * 100, 1), MAX_SINGLE_POSITION_PCT)

    return {
        'position_pct': position_pct,
        'kelly_raw_pct': round(kelly_f * 100, 1),
        'kelly_half_pct': round(actual_f * 100, 1),
        'win_rate': round(p, 3),
        'profit_loss_ratio': round(b, 2),
        'safety_factor': safety_factor,
    }


# ────────────────────────── ATR 仓位法 ──────────────────────────

@require_real_data
def atr_position(ts_code, total_capital, risk_per_trade_pct=2.0, atr_period=14):
    """基于 ATR 的仓位计算

    每笔交易风险 = 总资金 * risk_per_trade_pct%
    仓位 = 每笔风险金额 / (N * ATR)
    N 通常取2（2倍ATR止损）

    Args:
        ts_code: 股票代码
        total_capital: 总资金（元）
        risk_per_trade_pct: 单笔风险占总资金比例（默认2%）
        atr_period: ATR 周期

    Returns:
        dict: 建议买入股数和金额
    """
    end = datetime.now().strftime('%Y%m%d')
    start = (datetime.now() - timedelta(days=atr_period * 3)).strftime('%Y%m%d')

    df = get_daily(ts_code, start_date=start, end_date=end)
    if df.empty or len(df) < atr_period:
        return mark_unavailable('atr_position', f'{ts_code} 数据不足，无法计算ATR')

    df = df.sort_values('trade_date').reset_index(drop=True)

    # 计算 ATR
    high = df['high'].astype(float)
    low = df['low'].astype(float)
    close = df['close'].astype(float)

    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = float(tr.tail(atr_period).mean())

    latest_close = float(df.iloc[-1]['close'])
    risk_amount = total_capital * (risk_per_trade_pct / 100)
    stop_distance = 2 * atr  # 2倍ATR止损

    if stop_distance <= 0:
        return mark_unavailable('atr_position', 'ATR计算异常')

    # 建议买入股数（A股100股整数倍）
    raw_shares = risk_amount / stop_distance
    shares = int(raw_shares // 100) * 100
    if shares < 100:
        shares = 100

    buy_amount = shares * latest_close
    position_pct = (buy_amount / total_capital) * 100

    return stamp_output({
        'code': ts_code,
        'latest_close': latest_close,
        'atr': round(atr, 3),
        'stop_distance': round(stop_distance, 3),
        'stop_loss_price': round(latest_close - stop_distance, 3),
        'suggested_shares': shares,
        'buy_amount': round(buy_amount, 2),
        'position_pct': round(min(position_pct, MAX_SINGLE_POSITION_PCT), 1),
        'risk_amount': round(risk_amount, 2),
        'risk_per_trade_pct': risk_per_trade_pct,
    }, 'tushare:daily', end)


# ────────────────────────── 组合相关性检查 ──────────────────────────

@require_real_data
def check_portfolio_correlation(holdings, lookback_days=60):
    """检查持仓组合相关性

    避免所有持仓高度正相关（同涨同跌），达不到风险分散效果。

    Args:
        holdings: 持仓列表 [{'code': '600010.SH', 'name': '包钢股份', 'weight': 0.5}, ...]
        lookback_days: 相关性计算回看天数

    Returns:
        dict: 相关性矩阵和风险评估
    """
    if len(holdings) < 2:
        return {'risk': 'N/A', 'reason': '持仓不足2只，无法计算相关性'}

    end = datetime.now().strftime('%Y%m%d')
    start = (datetime.now() - timedelta(days=lookback_days * 2)).strftime('%Y%m%d')

    # 获取各持仓的日线收益率
    returns_dict = {}
    for h in holdings:
        code = h['code']
        df = get_daily(code, start_date=start, end_date=end)
        if df.empty or len(df) < 20:
            continue
        df = df.sort_values('trade_date').tail(lookback_days)
        df['return'] = df['close'].astype(float).pct_change()
        returns_dict[code] = df.set_index('trade_date')['return']

    if len(returns_dict) < 2:
        return mark_unavailable('correlation', '有效持仓数据不足2只')

    # 构建收益率矩阵
    returns_df = pd.DataFrame(returns_dict).dropna()
    if len(returns_df) < 10:
        return mark_unavailable('correlation', '重叠交易日不足10天')

    corr_matrix = returns_df.corr()

    # 计算平均相关性
    n = len(corr_matrix)
    upper_tri = corr_matrix.where(np.triu(np.ones((n, n), dtype=bool), k=1))
    avg_corr = float(upper_tri.stack().mean())

    # 风险判断
    if avg_corr > 0.8:
        risk_level = 'high'
        advice = '持仓高度相关，缺乏分散化，建议增加不同板块标的'
    elif avg_corr > 0.5:
        risk_level = 'medium'
        advice = '持仓中度相关，可适当增加低相关标的'
    elif avg_corr > 0.2:
        risk_level = 'low'
        advice = '持仓相关性较低，分散化效果良好'
    else:
        risk_level = 'excellent'
        advice = '持仓相关性极低，风险分散效果优秀'

    # 高相关配对提示
    high_corr_pairs = []
    for i in range(n):
        for j in range(i + 1, n):
            val = float(corr_matrix.iloc[i, j])
            if val > 0.7:
                code_i = corr_matrix.index[i]
                code_j = corr_matrix.columns[j]
                high_corr_pairs.append({
                    'pair': [code_i, code_j],
                    'correlation': round(val, 3),
                })

    return stamp_output({
        'avg_correlation': round(avg_corr, 3),
        'risk_level': risk_level,
        'advice': advice,
        'high_corr_pairs': high_corr_pairs,
        'correlation_matrix': {
            str(k): {str(kk): round(vv, 3) for kk, vv in v.items()}
            for k, v in corr_matrix.to_dict().items()
        },
    }, 'tushare:daily', end)


# ────────────────────────── 总仓位动态管理 ──────────────────────────

@require_real_data
def calc_total_position_limit(market_sentiment_score=None):
    """计算当前市场环境下的总仓位上限

    根据市场情绪分数动态调整允许的总仓位。

    Args:
        market_sentiment_score: 情绪分数 (0-100)，None则自动获取

    Returns:
        dict: 总仓位建议
    """
    if market_sentiment_score is None:
        # 自动获取市场温度（用涨跌比+指数位置简单估算）
        market_sentiment_score = _quick_market_score()

    if market_sentiment_score is None:
        return {
            'max_position_pct': 60,
            'reason': '无法获取市场数据，默认60%仓位上限',
        }

    score = market_sentiment_score

    # 仓位映射：非线性映射
    if score <= 20:
        max_pct = 30
        advice = '极度恐慌，轻仓观望，仅限底仓'
    elif score <= 40:
        max_pct = 50
        advice = '市场谨慎，半仓运作'
    elif score <= 60:
        max_pct = 70
        advice = '中性市场，正常仓位'
    elif score <= 80:
        max_pct = 80
        advice = '市场积极，可适当加仓'
    else:
        max_pct = 60  # 极度贪婪反而要控仓
        advice = '极度贪婪，注意回调风险，控制仓位'

    return stamp_output({
        'market_score': score,
        'max_position_pct': max_pct,
        'advice': advice,
    }, 'tushare:computed', datetime.now().strftime('%Y%m%d'))


def _quick_market_score():
    """快速市场温度估算"""
    try:
        today = datetime.now().strftime('%Y%m%d')
        start = (datetime.now() - timedelta(days=10)).strftime('%Y%m%d')

        # 获取上证指数
        idx_df = ts_call('index_daily', ts_code='000001.SH',
                         start_date=start, end_date=today,
                         fields='trade_date,close,pct_chg')
        if idx_df.empty:
            return None

        idx_df = idx_df.sort_values('trade_date')
        recent_changes = idx_df['pct_chg'].astype(float).tail(5)
        avg_change = float(recent_changes.mean())

        # 简单映射 -3% ~ +3% → 0 ~ 100
        score = int(min(max((avg_change + 3) / 6 * 100, 0), 100))
        return score
    except Exception as e:
        logger.warning(f'市场温度获取失败: {e}')
        return None


# ────────────────────────── 最大回撤监控 ──────────────────────────

def check_portfolio_drawdown(holdings_with_cost):
    """检查组合回撤

    Args:
        holdings_with_cost: [{'code': '...', 'name': '...', 'cost': 10.0,
                              'current': 9.5, 'quantity': 500, 'weight': 0.3}, ...]

    Returns:
        dict: 回撤分析
    """
    if not holdings_with_cost:
        return {'drawdown_pct': 0, 'status': 'no_holdings'}

    total_cost = 0
    total_current = 0
    stock_drawdowns = []

    for h in holdings_with_cost:
        cost = h['cost'] * h['quantity']
        current = h['current'] * h['quantity']
        total_cost += cost
        total_current += current
        dd = ((h['current'] - h['cost']) / h['cost']) * 100
        stock_drawdowns.append({
            'code': h['code'],
            'name': h.get('name', ''),
            'pnl_pct': round(dd, 2),
            'pnl_amount': round(current - cost, 2),
        })

    portfolio_pnl = ((total_current - total_cost) / total_cost) * 100 if total_cost > 0 else 0

    status = 'normal'
    action = ''
    if portfolio_pnl < -MAX_DRAWDOWN_CIRCUIT:
        status = 'circuit_break'
        action = f'组合回撤{portfolio_pnl:.1f}%，触发熔断线（-{MAX_DRAWDOWN_CIRCUIT}%），建议停止交易'
    elif portfolio_pnl < -MAX_DRAWDOWN_ALERT:
        status = 'alert'
        action = f'组合回撤{portfolio_pnl:.1f}%，触及警报线（-{MAX_DRAWDOWN_ALERT}%），建议减仓'

    # 找出最大亏损个股
    worst = sorted(stock_drawdowns, key=lambda x: x['pnl_pct'])

    return {
        'portfolio_pnl_pct': round(portfolio_pnl, 2),
        'total_cost': round(total_cost, 2),
        'total_current': round(total_current, 2),
        'status': status,
        'action': action,
        'stock_details': stock_drawdowns,
        'worst_stock': worst[0] if worst else None,
    }


# ────────────────────────── 综合仓位建议 ──────────────────────────

@require_real_data
def get_position_advice(ts_code, total_capital, win_rate=None, pl_ratio=None):
    """综合仓位建议（合并多种方法）

    Args:
        ts_code: 股票代码
        total_capital: 总资金
        win_rate: 策略胜率（可选，来自回测结果）
        pl_ratio: 盈亏比（可选，来自回测结果）

    Returns:
        dict: 综合仓位建议
    """
    suggestions = []

    # 方法1: ATR仓位
    atr_result = atr_position(ts_code, total_capital)
    if atr_result.get('position_pct'):
        suggestions.append(('ATR法', atr_result['position_pct']))

    # 方法2: 凯利公式（如果有胜率数据）
    if win_rate and pl_ratio:
        kelly_result = kelly_position(win_rate, pl_ratio)
        if kelly_result.get('position_pct', 0) > 0:
            suggestions.append(('凯利公式', kelly_result['position_pct']))

    # 方法3: 市场环境上限
    market_limit = calc_total_position_limit()
    max_total = market_limit.get('max_position_pct', 70)

    if not suggestions:
        # 默认保守建议
        final_pct = min(20, max_total)
        method = '默认保守'
    else:
        # 取各方法的最小值（最保守）
        final_pct = min(s[1] for s in suggestions)
        final_pct = min(final_pct, max_total, MAX_SINGLE_POSITION_PCT)
        method = '+'.join(s[0] for s in suggestions)

    shares = int((total_capital * final_pct / 100) / max(atr_result.get('latest_close', 1), 0.01) // 100) * 100

    return stamp_output({
        'code': ts_code,
        'suggested_position_pct': round(final_pct, 1),
        'suggested_shares': max(shares, 100),
        'method': method,
        'market_limit_pct': max_total,
        'details': {s[0]: s[1] for s in suggestions},
        'atr_detail': atr_result if isinstance(atr_result, dict) else {},
    }, 'tushare:computed', datetime.now().strftime('%Y%m%d'))


# 别名函数，保持向后兼容
calculate_position = get_position_advice


# ═══════════════════════════════════════════════════════════════
# OCR持仓自动识别与增量同步
# ═══════════════════════════════════════════════════════════════

@dataclass
class HoldingInfo:
    """持仓信息"""
    code: str           # 带后缀的代码，如 "600010.SH"
    name: str           # 股票名称
    quantity: int       # 持仓数量
    cost_price: float   # 成本价


class PortfolioOCRParser:
    """持仓截图OCR文本解析器"""

    @classmethod
    def parse_text(cls, text: str) -> List[HoldingInfo]:
        """解析OCR识别的持仓文本

        支持格式：
        - 同花顺: 600010 包钢股份 2.627 2.88 9.62 10000 10000
        - 东方财富: 类似格式
        """
        holdings = []
        lines = text.strip().split('\n')

        for line in lines:
            holding = cls._parse_line(line.strip())
            if holding:
                holdings.append(holding)

        return holdings

    @classmethod
    def _parse_line(cls, line: str) -> Optional[HoldingInfo]:
        """解析单行文本"""
        if not line:
            return None

        # 匹配6位股票代码
        code_match = re.search(r'(\d{6})', line)
        if not code_match:
            return None

        code = code_match.group(1)

        # 判断市场
        if code.startswith('6'):
            ts_code = f"{code}.SH"
        elif code.startswith('0') or code.startswith('3'):
            ts_code = f"{code}.SZ"
        else:
            return None

        # 提取数字
        numbers = re.findall(r'(\d+\.?\d*)', line)
        if len(numbers) < 2:
            return None

        try:
            # 分离价格和整数
            prices = []
            integers = []
            for n in numbers:
                if '.' in n:
                    prices.append(float(n))
                else:
                    val = int(n)
                    if val != int(code):
                        integers.append(val)

            if not prices:
                return None

            cost_price = prices[0]

            # 找持仓数量（大于100的整数）
            quantity = 0
            for i in sorted(integers, reverse=True):
                if 100 <= i < 100000000:
                    quantity = i
                    break

            if quantity == 0 and len(integers) >= 2:
                quantity = integers[-2]

            if quantity == 0:
                return None

            # 提取名称
            name = cls._extract_name(line, code)

            return HoldingInfo(
                code=ts_code,
                name=name,
                quantity=quantity,
                cost_price=cost_price,
            )
        except Exception as e:
            logger.warning(f"解析失败: {line}, 错误: {e}")
            return None

    @classmethod
    def _extract_name(cls, line: str, code: str) -> str:
        """从行中提取股票名称"""
        # 代码后面的中文
        parts = line.split(code)
        if len(parts) > 1:
            after_code = parts[1].strip()
            # 取第一个连续中文字符串
            chinese = re.findall(r'[\u4e00-\u9fa5]+', after_code)
            if chinese:
                return chinese[0]
        return ""


class PortfolioSyncManager:
    """持仓同步管理器 - 增量更新，不覆盖历史"""

    def __init__(self, db_path: str = None):
        if db_path is None:
            from core.database import DB_PATH
            db_path = str(DB_PATH)
        self.db_path = db_path

    def _get_connection(self):
        from core.l2_pg import connect_compat
        return connect_compat()

    def sync_holdings(self, new_holdings: List[HoldingInfo], owner: str = 'default') -> Dict:
        """同步持仓 - 增量更新

        Returns:
            {
                'success': bool,
                'timestamp': str,
                'summary': {'added': n, 'updated': n, 'closed': n, ...},
                'changes': {'added': [...], 'increased': [...], ...}
            }
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        # 获取现有持仓
        existing = self._get_existing_holdings(cursor, owner)

        changes = {
            'added': [],
            'increased': [],
            'decreased': [],
            'cost_changed': [],
            'unchanged': [],
            'closed': []
        }

        new_codes = {h.code for h in new_holdings}
        existing_codes = set(existing.keys())

        # 处理新持仓
        for holding in new_holdings:
            code = holding.code

            if code not in existing:
                # 新增持仓
                self._add_holding(cursor, holding, owner, timestamp)
                changes['added'].append(f"{holding.name}({code}): 买入{holding.quantity}股 @ {holding.cost_price}")
            else:
                old = existing[code]
                old_qty = old['shares']
                old_cost = old['cost_price']

                if holding.quantity > old_qty:
                    # 加仓
                    self._update_holding(cursor, holding, owner, timestamp)
                    changes['increased'].append(
                        f"{holding.name}({code}): {old_qty} → {holding.quantity}股 (+{holding.quantity - old_qty})"
                    )
                elif holding.quantity < old_qty:
                    # 减仓
                    self._update_holding(cursor, holding, owner, timestamp)
                    changes['decreased'].append(
                        f"{holding.name}({code}): {old_qty} → {holding.quantity}股 (-{old_qty - holding.quantity})"
                    )
                elif abs(holding.cost_price - old_cost) > 0.001:
                    # 成本价变化（可能是做T）
                    self._update_holding(cursor, holding, owner, timestamp)
                    changes['cost_changed'].append(
                        f"{holding.name}({code}): 成本 {old_cost} → {holding.cost_price}"
                    )
                else:
                    changes['unchanged'].append(f"{holding.name}({code}): {holding.quantity}股")

        # 处理清仓
        for code in existing_codes - new_codes:
            old = existing[code]
            self._close_holding(cursor, code, owner, timestamp)
            changes['closed'].append(f"{old['name']}({code}): 清仓 {old['shares']}股")

        conn.commit()
        conn.close()

        summary = {k: len(v) for k, v in changes.items()}

        return {
            'success': True,
            'timestamp': timestamp,
            'summary': summary,
            'changes': changes
        }

    def _get_existing_holdings(self, cursor, owner: str) -> Dict:
        """获取现有持仓"""
        cursor.execute('''
            SELECT code,name,quantity,cost_price
            FROM current_positions
            WHERE owner=? AND quantity>0
        ''', (owner,))

        return {
            row[0]: {'name': row[1], 'shares': row[2], 'cost_price': row[3]}
            for row in cursor.fetchall()
        }

    def _add_holding(self, cursor, holding: HoldingInfo, owner: str, timestamp: str):
        """添加新持仓"""
        cursor.execute('''
            INSERT INTO current_positions(
                owner,code,name,quantity,cost_price,source,
                confirmed_at,updated_at
            )
            VALUES(?,?,?,?,?,'position_manager',?,?)
            ON CONFLICT(owner,code) DO UPDATE SET
              name=excluded.name,quantity=excluded.quantity,
              cost_price=excluded.cost_price,source=excluded.source,
              confirmed_at=excluded.confirmed_at,
              updated_at=excluded.updated_at
        ''', (
            owner, holding.code, holding.name, holding.quantity,
            holding.cost_price, timestamp, timestamp
        ))

    def _update_holding(self, cursor, holding: HoldingInfo, owner: str, timestamp: str):
        """更新持仓"""
        cursor.execute('''
            UPDATE current_positions
            SET quantity=?,cost_price=?,name=?,source='position_manager',
                confirmed_at=?,updated_at=?
            WHERE code = ? AND owner = ?
        ''', (holding.quantity, holding.cost_price, holding.name, timestamp,
              timestamp, holding.code, owner))

    def _close_holding(self, cursor, code: str, owner: str, timestamp: str):
        """清仓"""
        cursor.execute('''
            UPDATE current_positions
            SET quantity=0,source='position_manager',
                confirmed_at=?,updated_at=?
            WHERE code = ? AND owner = ?
        ''', (timestamp, timestamp, code, owner))


# ═══════════════════════════════════════════════════════════════
# 便捷函数
# ═══════════════════════════════════════════════════════════════

def sync_portfolio_from_ocr(ocr_text: str, owner: str = 'default') -> Dict:
    """从OCR文本同步持仓（一键函数）

    Args:
        ocr_text: OCR识别的持仓文本
        owner: 用户标识，如 'aunt', 'master'

    Returns:
        同步结果
    """
    # 解析
    holdings = PortfolioOCRParser.parse_text(ocr_text)

    if not holdings:
        return {
            'success': False,
            'error': '未识别到有效持仓数据',
            'holdings': []
        }

    # 同步
    manager = PortfolioSyncManager()
    result = manager.sync_holdings(holdings, owner)
    result['parsed_holdings'] = [
        {'code': h.code, 'name': h.name, 'quantity': h.quantity, 'cost_price': h.cost_price}
        for h in holdings
    ]

    return result


def format_sync_result(result: Dict) -> str:
    """格式化同步结果为飞书消息"""
    if not result.get('success'):
        return f"持仓同步失败: {result.get('error', '未知错误')}"

    lines = ["持仓同步完成", "=" * 30]

    summary = result.get('summary', {})
    changes = result.get('changes', {})

    # 统计
    total = sum(summary.values())
    lines.append(f"共处理 {total} 只股票")
    lines.append("")

    # 详细变更
    for change_type, items in changes.items():
        if not items:
            continue

        emoji = {
            'added': '+',
            'increased': '▲',
            'decreased': '▼',
            'cost_changed': '~',
            'closed': '×',
            'unchanged': '='
        }.get(change_type, '-')

        lines.append(f"{emoji} {change_type} ({len(items)}):")
        for item in items:
            lines.append(f"  {item}")
        lines.append("")

    lines.append(f"同步时间: {result.get('timestamp', '')}")

    return '\n'.join(lines)
