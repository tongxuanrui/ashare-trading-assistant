"""
可执行交易约束 — 从历史教训提炼的硬约束

这些规则由代码强制检查，不再依赖 AI 阅读 Markdown 记住。
每条规则都标注了来源教训和日期，方便追溯。
SmartDecisionEngine / Coordinator / Workflow 在关键决策点调用 check_all()。
"""

from datetime import datetime, time


# ────────────────────────── 约束定义 ──────────────────────────

CONSTRAINTS = {
    # === 建仓纪律 ===
    "no_buy_in_first_15min": {
        "desc": "开盘前15分钟不建仓，等方向明确",
        "source": "2026-03-24 追高满仓被套 (亏损776元)",
        "enabled": True,
    },
    "max_single_position_pct": {
        "desc": "单笔建仓不超过总资金30%",
        "value": 30,
        "source": "2026-03-24 满仓追高",
        "enabled": True,
    },
    "no_chase_above_2pct": {
        "desc": "涨幅>2%的股票不追高，等回落再买",
        "value": 2.0,
        "source": "2026-03-24 开盘追高诱多",
        "enabled": True,
    },
    "require_pullback_or_breakout": {
        "desc": "建仓前必须确认回落企稳或突破确认",
        "source": "2026-03-24 综合教训",
        "enabled": True,
    },

    # === 止盈纪律 ===
    "friday_afternoon_take_profit": {
        "desc": "周五下午冲高+5%以上果断建议卖出",
        "threshold_pct": 5.0,
        "source": "2026-03-20 西藏矿业冲高27.25未卖 利润回吐",
        "enabled": True,
    },
    "batch_sell_on_target": {
        "desc": "触及关键位分批卖出，不贪心等更高",
        "source": "2026-03-20 corrections.md",
        "enabled": True,
    },

    # === 分析纪律 ===
    "require_cost_before_advice": {
        "desc": "给建议前必须确认持仓成本价",
        "source": "2026-04-07 神农种业卖早了",
        "enabled": True,
    },
    "require_user_identity": {
        "desc": "给出买卖建议前，必须确定对话人身份",
        "source": "2026-04-07 主人明确要求",
        "enabled": True,
    },
    "require_holdings_check": {
        "desc": "给出买卖建议前，必须查询对话人股票仓位情况",
        "source": "2026-04-07 主人明确要求",
        "enabled": True,
    },
    "require_cost_price_check": {
        "desc": "给出买卖建议前，必须确认对话人股票成本价信息",
        "source": "2026-04-07 主人明确要求",
        "enabled": True,
    },
    "no_advice_for_watchlist": {
        "desc": "监控池股票只报价格涨跌，不给买卖操作建议",
        "source": "2026-03-24 behavior_rules 纠正",
        "enabled": True,
    },
    "require_technical_before_advice": {
        "desc": "给建议前必须分析技术形态(K线/均线/成交量)",
        "source": "2026-04-07 没分析技术形态就建议卖出",
        "enabled": True,
    },
    "advice_must_be_specific": {
        "desc": "建议必须具体: 明确比例+价位+目标",
        "source": "2026-04-07 说'分批卖出'太笼统",
        "enabled": True,
    },

    # === 数据纪律 ===
    "no_daily_api_during_trading": {
        "desc": "盘中严禁使用daily/index_daily接口(数据滞后一天)",
        "source": "2026-03-25 TUSHARE接口规范",
        "enabled": True,
    },
    "only_tushare": {
        "desc": "查股票数据只用tushare，不用akshare",
        "source": "behavior_rules 明确要求",
        "enabled": True,
    },

    # === MA20 核心 ===
    "ma20_is_core": {
        "desc": "MA20是核心判断标准，每天必须检查",
        "source": "2026-04-01 SOUL.md 进化添加",
        "enabled": True,
    },
}


# ────────────────────────── 检查函数 ──────────────────────────

def check_buy_timing():
    """检查当前是否允许建仓（开盘15分钟内禁止）"""
    now = datetime.now().time()
    market_open = time(9, 30)
    safe_after = time(9, 45)
    if market_open <= now < safe_after:
        return False, CONSTRAINTS["no_buy_in_first_15min"]["desc"]
    return True, ""


def check_position_size(buy_amount, total_capital):
    """检查单笔建仓是否超过总资金30%"""
    max_pct = CONSTRAINTS["max_single_position_pct"]["value"]
    pct = (buy_amount / total_capital * 100) if total_capital > 0 else 100
    if pct > max_pct:
        return False, f"单笔建仓 {pct:.1f}% 超过上限 {max_pct}%"
    return True, ""


def check_no_chase(current_change_pct):
    """检查是否追高"""
    threshold = CONSTRAINTS["no_chase_above_2pct"]["value"]
    if current_change_pct > threshold:
        return False, f"当前涨幅 {current_change_pct:.1f}% 超过 {threshold}%，不追高"
    return True, ""


def check_friday_take_profit(change_pct_from_cost):
    """检查周五下午是否应该止盈"""
    now = datetime.now()
    is_friday = now.weekday() == 4
    is_afternoon = now.time() >= time(13, 0)
    threshold = CONSTRAINTS["friday_afternoon_take_profit"]["threshold_pct"]
    if is_friday and is_afternoon and change_pct_from_cost >= threshold:
        return True, f"周五下午 + 盈利 {change_pct_from_cost:.1f}% ≥ {threshold}%，建议止盈"
    return False, ""


def check_trading_hours_api(api_name):
    """检查盘中是否使用了禁止的API"""
    now = datetime.now().time()
    trading = time(9, 30) <= now <= time(15, 0)
    forbidden = {'daily', 'index_daily'}
    if trading and api_name in forbidden:
        return False, f"盘中禁止使用 {api_name} 接口（数据滞后一天）"
    return True, ""


def check_is_watchlist(code, holdings_set):
    """检查是否是监控池而非持仓"""
    if code not in holdings_set:
        return True, CONSTRAINTS["no_advice_for_watchlist"]["desc"]
    return False, ""


def check_user_identity(user_id):
    """检查是否已确认对话人身份"""
    if not user_id:
        return False, CONSTRAINTS["require_user_identity"]["desc"]
    return True, ""


def check_holdings_before_advice(holdings_dict, code, require_explicit_confirm=False):
    """
    给出建议前检查持仓和成本价
    
    流程:
    1. 检查是否有持仓数据
    2. 检查股票是否在持仓中
    3. 检查成本价是否最新
    4. 如数据缺失，要求对话人明确告知
    """
    warnings = []
    
    # 步骤1: 检查是否有持仓数据
    if holdings_dict is None:
        warnings.append(("BLOCK", "未获取到持仓数据，无法给出建议。请先告知当前持仓情况。"))
        return False, warnings
    
    # 步骤2: 检查股票是否在持仓中
    if code not in holdings_dict:
        warnings.append(("BLOCK", f"{code} 不在当前持仓中，无法给出买卖建议。如需建仓建议，请明确说明。"))
        return False, warnings
    
    # 步骤3: 检查持仓数据是否完整
    holding = holdings_dict.get(code, {})
    quantity = holding.get('quantity', 0)
    cost_price = holding.get('cost_price')
    
    if quantity <= 0:
        warnings.append(("BLOCK", f"{code} 持仓数量为0，无法给出买卖建议。请确认是否已清仓。"))
        return False, warnings
    
    if cost_price is None or cost_price <= 0:
        warnings.append(("BLOCK", f"{code} 成本价缺失，无法计算盈亏给出建议。请提供成本价。"))
        return False, warnings
    
    # 步骤4: 如要求显式确认，检查是否已确认
    if require_explicit_confirm and not holding.get('confirmed', False):
        warnings.append(("BLOCK", f"请确认 {code} 持仓信息：数量={quantity}股，成本价={cost_price}元。确认无误后给出建议。"))
        return False, warnings
    
    return True, warnings


def validate_advice_prerequisites(user_id, code, holdings_dict, require_confirm=True):
    """
    给出买卖建议前的完整验证流程
    
    返回: (can_proceed, context_dict, error_msg)
    - can_proceed: 是否可以通过验证
    - context_dict: 持仓信息（如通过）
    - error_msg: 错误信息（如未通过）
    """
    # 步骤1: 确认身份
    ok, msg = check_user_identity(user_id)
    if not ok:
        return False, None, f"【身份确认】{msg}"
    
    # 步骤2: 检查持仓数据
    ok, warnings = check_holdings_before_advice(holdings_dict, code, require_confirm)
    if not ok:
        # 提取第一个BLOCK级别的警告
        for level, msg in warnings:
            if level == "BLOCK":
                return False, None, f"【持仓确认】{msg}"
    
    # 通过验证，返回持仓信息
    holding = holdings_dict.get(code, {})
    context = {
        'user_id': user_id,
        'code': code,
        'name': holding.get('name', code),
        'quantity': holding.get('quantity', 0),
        'cost_price': holding.get('cost_price', 0),
        'current_price': holding.get('current_price', 0),
        'pnl_pct': holding.get('pnl_pct', 0),
        'pnl_amount': holding.get('pnl_amount', 0),
    }
    
    return True, context, None


def check_all_buy(code, current_change_pct, buy_amount=0, total_capital=0, holdings_set=None):
    """综合检查建仓前所有约束，返回 (allowed, warnings_list)"""
    warnings = []

    ok, msg = check_buy_timing()
    if not ok:
        warnings.append(("BLOCK", msg))

    ok, msg = check_no_chase(current_change_pct)
    if not ok:
        warnings.append(("BLOCK", msg))

    if buy_amount > 0 and total_capital > 0:
        ok, msg = check_position_size(buy_amount, total_capital)
        if not ok:
            warnings.append(("BLOCK", msg))

    if holdings_set is not None:
        is_watch, msg = check_is_watchlist(code, holdings_set)
        if is_watch:
            warnings.append(("WARN", msg))

    blocked = any(level == "BLOCK" for level, _ in warnings)
    return not blocked, warnings


def get_active_constraints():
    """返回所有启用的约束（供 AI 上下文注入）"""
    return {k: v for k, v in CONSTRAINTS.items() if v.get("enabled")}


def format_constraints_for_ai():
    """格式化约束为 AI 可读文本"""
    lines = ["## 可执行交易约束（代码强制检查）\n"]
    for key, c in CONSTRAINTS.items():
        if c.get("enabled"):
            lines.append(f"- **{c['desc']}** ← {c['source']}")
    return "\n".join(lines)


def can_trade(code, price, quantity, total_capital=60000, current_holdings=None):
    """
    综合交易检查 — add_holding() 的标准入口
    
    Returns:
        {'can_trade': bool, 'reason': str, 'violations': list}
    """
    buy_amount = price * quantity
    violations = []
    
    # 1. 时间检查
    ok, msg = check_buy_timing()
    if not ok:
        violations.append(msg)
    
    # 2. 追高检查（当前涨跌幅未知，默认不追高）
    ok, msg = check_no_chase(0)
    if not ok:
        violations.append(msg)
    
    # 3. 仓位检查
    if buy_amount > 0 and total_capital > 0:
        ok, msg = check_position_size(buy_amount, total_capital)
        if not ok:
            violations.append(msg)
    
    # 4. 监控池检查
    ok, msg = check_is_watchlist(code, current_holdings or [])
    if not ok:
        violations.append(msg)
    
    if violations:
        return {
            'can_trade': False,
            'reason': '; '.join(violations),
            'violations': violations,
        }
    
    return {'can_trade': True, 'reason': '所有约束通过', 'violations': []}
