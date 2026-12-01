"""
K2.6 后置校验桥接 — 在 K2.6 给出建议后，用盘感规则引擎做最终校验

使用方式:
    from core.k26_postcheck import postcheck_k26_recommendation
    
    # K2.6 输出后
    final = postcheck_k26_recommendation(
        code='000938',
        k26_result={'direction': 'buy', 'confidence': 8, 'score': 72},
        market_ctx={...}  # 当前市场/板块/L2数据
    )
    if final['vetoed']:
        push_warning(final['veto_reasons'])
    else:
        push_recommendation(final)
"""
import sys
sys.path.insert(0, '.')

import logging
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)


def postcheck_k26_recommendation(
    code: str,
    k26_result: Dict[str, Any],
    market_ctx: Dict[str, Any],
    stock_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    K2.6建议后置校验
    
    Args:
        code: 股票代码
        k26_result: K2.6输出 {direction, confidence, score, stop_loss, target, ...}
        market_ctx: 市场环境 {market_pct, pool_down_ratio, index_below_ma20, ...}
        stock_ctx: 个股数据 {price, ma20, turnover, l2_bs_ratio, sector_phase, ...}
                   如为None则自动获取
    
    Returns:
        {
            'code': str,
            'vetoed': bool,
            'veto_reasons': list,
            'warnings': list,
            'original_score': int,
            'adjusted_score': int,
            'score_adjust': int,
            'triggered_rules': list,
            'final_direction': str,  # 'buy'/'sell'/'hold'/'vetoed'
            'k26_result': dict,      # 原始K2.6输出
        }
    """
    from rules.heuristic_engine import evaluate
    
    # 构建 context
    ctx = {}
    ctx.update(market_ctx or {})
    
    if stock_ctx:
        ctx.update(stock_ctx)
    else:
        # 自动获取个股数据
        try:
            ctx.update(_auto_fetch_stock_ctx(code))
        except Exception as e:
            logger.warning(f"自动获取{code}数据失败: {e}")
    
    # 注入 K2.6 输出
    ctx['k26_confidence'] = k26_result.get('confidence', 5)
    ctx['five_dim'] = k26_result.get('score', 50)
    ctx['five_dim_total'] = ctx['five_dim']
    
    # 注入持仓状态
    try:
        from core.database import get_current_holdings
        holdings = get_current_holdings()
        ctx['is_holding'] = code in (holdings or {})
    except Exception:
        ctx['is_holding'] = False
    
    # 运行规则引擎
    direction = k26_result.get('direction', 'hold')
    if direction == 'buy':
        result = evaluate(ctx, action_filter='buy')
    elif direction == 'sell':
        result = evaluate(ctx, action_filter='sell')
    else:
        result = evaluate(ctx, action_filter='all')
    
    original_score = k26_result.get('score', 50)
    adjusted_score = max(0, min(100, original_score + result.score_adjust))
    
    final_direction = direction
    if result.is_vetoed:
        final_direction = 'vetoed'
    
    output = {
        'code': code,
        'vetoed': result.is_vetoed,
        'veto_reasons': [v['reason'] for v in result.vetoes],
        'warnings': [w['reason'] for w in result.warnings],
        'original_score': original_score,
        'adjusted_score': adjusted_score,
        'score_adjust': result.score_adjust,
        'triggered_rules': result.triggered_rules,
        'final_direction': final_direction,
        'k26_result': k26_result,
    }
    
    # 日志
    if result.is_vetoed:
        logger.warning(f"[{code}] K2.6建议被否决: {output['veto_reasons']}")
    elif result.score_adjust != 0:
        logger.info(f"[{code}] 分数调整: {original_score} → {adjusted_score} ({result.score_adjust:+d})")
    
    return output


def _auto_fetch_stock_ctx(code: str) -> Dict[str, Any]:
    """自动获取个股上下文数据"""
    ctx = {}
    
    try:
        from core.realtime_api import get_price_now
        data = get_price_now(code)
        if data:
            ctx['price'] = data.get('price', 0)
            ctx['stock_chg'] = data.get('change', 0)
    except Exception:
        pass
    
    try:
        from core.database import get_conn
        import sqlite3
        with get_conn() as conn:
            # MA20
            row = conn.execute("""
                SELECT close FROM daily_prices 
                WHERE code=? ORDER BY trade_date DESC LIMIT 20
            """, (code,)).fetchall()
            if row and len(row) >= 20:
                closes = [r['close'] for r in row]
                ma20 = sum(closes[:20]) / 20
                ctx['ma20'] = ma20
                if ctx.get('price'):
                    ctx['ma20_deviation'] = (ctx['price'] - ma20) / ma20
            
            # L2
            from core.l2_pg import fetchone
            l2_row = fetchone("""
                SELECT order_buy_ratio, trans_buy_ratio, trans_total
                FROM l2_daily_summary
                WHERE code=%s ORDER BY trade_date DESC LIMIT 1
            """, (code,))
            if l2_row:
                ctx['order_buy_ratio'] = l2_row[0] or 1.0
                ctx['trans_buy_ratio'] = l2_row[1] or 1.0
                ctx['l2_total_count'] = l2_row[2] or 0
            
            # 板块
            from core.business_store import sector_for_stock
            sector_name = sector_for_stock(code)
            if sector_name:
                ctx['sector_name'] = sector_name
                # 板块阶段
                phase_row = conn.execute("""
                    SELECT phase, heat_score FROM sector_rotation_history
                    WHERE sector_name=? ORDER BY date DESC LIMIT 1
                    """, (sector_name,)).fetchone()
                if phase_row:
                    ctx['sector_phase'] = phase_row['phase']
                    ctx['sector_score'] = phase_row['heat_score']
                    ctx['sector_heat'] = phase_row['heat_score']
    except Exception as e:
        logger.debug(f"自动获取上下文部分失败: {e}")
    
    return ctx
