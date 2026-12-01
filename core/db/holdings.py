"""
数据库子模块 - holdings
从 core/database.py 拆分而来
"""

import logging

logger = logging.getLogger("core.db.holdings")

from core.db.connection import get_conn, _get_conn


def _business_conn():
    from core.l2_pg import connect_compat
    return connect_compat()


def add_holding(code, name, action, quantity, price, cost_price=None, reason=None, total_after=None, validate=True, owner='default', batch_id=None, stop_loss=None, take_profit=None, cycle='swing', target_price=None):
    """
    添加持仓记录
    
    Args:
        validate: 是否检查交易约束（默认True）
        owner: 持仓人标识（默认'default'）
    
    Returns:
        dict: {'success': bool, 'error': str or None}
    """
    # 交易约束检查
    if validate and action == 'buy':
        try:
            from rules.trading_constraints import can_trade
            
            # 获取当前持仓
            current = get_current_holdings(owner=owner)
            current_shares = current.get(code, {}).get('total_after', 0)
            
            # 构建持仓列表
            holdings_list = [
                {'code': c, 'shares': info.get('total_after', 0)}
                for c, info in current.items()
            ]
            
            # 检查约束
            result = can_trade(
                code=code,
                price=price,
                quantity=quantity,
                total_capital=60000,  # 从配置读取
                current_holdings=holdings_list
            )
            
            if not result['can_trade']:
                # 记录违规交易
                add_error(
                    error_type='constraint_violation',
                    stock_code=code,
                    stock_name=name,
                    description=f"交易被阻止: {result.get('reason', '未知')}",
                    lesson=f"尝试买入 {quantity}股 @ {price}元，违反约束: {result.get('violations', [])}"
                )
                return {'success': False, 'error': result.get('reason', '交易约束检查失败')}
                
        except Exception as e:
            # 约束检查失败，记录但不阻止交易（降级）
            print(f"[database] 约束检查失败: {e}")
    
    with _business_conn() as conn:
        conn.execute(
            "INSERT INTO holdings (code, name, action, quantity, price, cost_price, reason, total_after, owner, batch_id, stop_loss, take_profit, cycle, target_price) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (code, name, action, quantity, price, cost_price, reason, total_after, owner, batch_id, stop_loss, take_profit, cycle, target_price)
        )
    if total_after is not None:
        try:
            from core.current_position_store import upsert_position
            upsert_position(
                owner=owner, code=code, name=name, quantity=max(0, int(total_after)),
                cost_price=cost_price, stop_loss=stop_loss, take_profit=take_profit,
                source="holdings_ledger", confirmed_at=None,
            )
        except Exception as exc:
            logger.exception("current_positions sync failed after holdings insert: %s", exc)
            return {'success': True, 'error': None, 'warning': f'持仓流水已写入，但当前持仓同步失败: {exc}'}
    
    return {'success': True, 'error': None}

def get_current_holdings(owner='default'):
    """
    获取当前持仓
    
    Args:
        owner: 持仓人标识（默认'default'，飞书用户可用sender_id）
    
    Returns:
        dict: {code: {name, total_after, cost_price, ...}, ...}
    """
    try:
        from core.current_position_store import get_positions, is_authoritative
        positions = get_positions(owner=owner) if is_authoritative() else []
        if positions:
            return {
                row['code']: {
                    'code': row['code'], 'name': row.get('name') or '',
                    'action': 'snapshot', 'quantity': row['quantity'],
                    'price': row.get('last_price'), 'cost_price': row.get('cost_price'),
                    'total_after': row['quantity'], 'ts': row['updated_at'], 'owner': row['owner'],
                    'stop_loss': row.get('stop_loss'), 'take_profit': row.get('take_profit'),
                }
                for row in positions
            }
    except Exception:
        logger.exception("current_positions read failed; falling back to legacy holdings ledger")
    with _business_conn() as conn:
        rows = conn.execute(
            "SELECT code, name, action, quantity, price, cost_price, total_after, ts, owner "
            "FROM holdings WHERE owner=? ORDER BY ts DESC",
            (owner,)
        ).fetchall()

    latest = {}
    for r in rows:
        if r['code'] not in latest:
            latest[r['code']] = dict(r)
    return {code: info for code, info in latest.items() if (info.get('total_after') or 0) > 0}

def get_current_holdings_by_sender(sender_id):
    """
    根据飞书sender_id获取持仓
    
    映射规则:
    -  -> 'tongxin' (童心)
    - 其他 -> 'default' (阿姨)
    """
    # 童心账号映射
    if sender_id == '':
        return get_current_holdings(owner='tongxin')
    else:
        return get_current_holdings(owner='default')

def get_holding_history(code=None, owner='default', limit=50):
    """
    获取持仓历史
    
    Args:
        code: 股票代码（可选）
        owner: 持仓人（默认'default'）
        limit: 返回条数
    """
    with _business_conn() as conn:
        if code:
            return conn.execute(
                "SELECT * FROM holdings WHERE code=? AND owner=? ORDER BY ts DESC LIMIT ?",
                (code, owner, limit)
            ).fetchall()
        return conn.execute(
            "SELECT * FROM holdings WHERE owner=? ORDER BY ts DESC LIMIT ?",
            (owner, limit)
        ).fetchall()

def add_trade_summary(code, name, buy_date, sell_date, buy_price, sell_price, quantity, pnl, pnl_pct, notes=None):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO trade_summary (code, name, buy_date, sell_date, buy_price, sell_price, quantity, pnl, pnl_pct, notes) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (code, name, buy_date, sell_date, buy_price, sell_price, quantity, pnl, pnl_pct, notes)
        )

def get_trade_pnl(days=90):
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM trade_summary WHERE sell_date >= date('now', ? || ' days') ORDER BY sell_date DESC",
            (f"-{days}",)
        ).fetchall()

def get_total_pnl():
    with get_conn() as conn:
        row = conn.execute(
            "SELECT SUM(pnl) as total_pnl, COUNT(*) as trade_count, "
            "SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as win_count, "
            "AVG(pnl_pct) as avg_pnl_pct "
            "FROM trade_summary"
        ).fetchone()
        return dict(row) if row else {}

def get_all_current_holdings() -> list:
    """获取当前所有持仓"""
    try:
        from core.current_position_store import get_positions, is_authoritative
        positions = get_positions(owner=None) if is_authoritative() else []
        if positions:
            return [
                {**row, 'shares': row['quantity'], 'user_id': row['owner']}
                for row in positions
            ]
    except Exception:
        logger.exception("current_positions read failed; falling back to current_holdings")
    with _business_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM current_holdings WHERE shares > 0"
        ).fetchall()
        return [dict(r) for r in rows]

def upsert_current_holding(code: str, name: str = None, shares: int = 0,
                           cost_price: float = None, stop_loss: float = None,
                           add_pos: float = None, reduce_pos: float = None,
                           target_pos: float = None, user_id: str = 'default'):
    """更新或插入当前持仓
    
    Args:
        user_id: 用户ID，默认'default'为主人，'mom'为阿姨
    """
    from core.current_position_store import upsert_position
    upsert_position(
        owner=user_id, code=code, name=name or '', quantity=max(0, int(shares)),
        cost_price=cost_price, stop_loss=stop_loss, source='api_upsert', confirmed_at=None,
    )

def remove_current_holding(code: str, owner: str = 'default'):
    """清空某股票持仓"""
    from core.current_position_store import get_positions, upsert_position
    existing = next((row for row in get_positions(owner=owner) if row['code'].split('.')[0] == code.split('.')[0]), None)
    if existing:
        upsert_position(
            owner=owner, code=existing['code'], name=existing.get('name') or '', quantity=0,
            cost_price=existing.get('cost_price'), stop_loss=existing.get('stop_loss'),
            source='api_remove', confirmed_at=None,
        )

def ensure_db():
    """确保数据库已初始化（幂等，可多次调用）"""
    if not DB_PATH.exists():
        init_db()
    else:
        with get_conn() as conn:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()]
            if 'holdings' not in tables:
                init_db()
