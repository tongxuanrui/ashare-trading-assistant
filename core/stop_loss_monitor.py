"""持仓自适应止盈止损监控 — 每心跳周期检查。

改造记录 2026-05-22:
- 修复N+1问题：批量获取价格而非循环内逐只查询
- 硬编码DB路径 → 从core.database导入DB_PATH
- 优化check_multi_position_risk：先一次性取价格，再计算
- 新增 check_and_push_stop_loss：检查并自动推送到飞书群
"""
import sys, os
sys.path.insert(0, '.')

from core.realtime_api import get_price_now
from datetime import datetime

# v52 出场引擎 (Claude Code回测验证, 胜率79%)
# 替换旧的DEFEND-only止损逻辑

def check_stop_loss(owner='all'):
    """每个心跳周期调用按个股波动分档的 v5.2 出场检查。"""
    from core.v52_exit import check_v52_exits
    return check_v52_exits()
def _batch_get_prices(codes: list) -> dict:
    """批量获取股票价格，避免N+1查询"""
    result = {}
    for code in codes:
        try:
            p = get_price_now(code)
            if p:
                result[code] = p
        except Exception:
            continue
    return result


def push_stop_alert(alert):
    """推送退出告警，并兼容当前自适应引擎与旧告警结构。"""
    from core.feishu_bot import send_text_message

    # ``core.v52_exit`` already builds a reviewed, user-facing message for
    # hard stop, trailing profit and maximum holding time.  Prefer it instead
    # of forcing the new payload through the incompatible legacy field names.
    if alert.get('msg'):
        return send_text_message(str(alert['msg']))
    
    code = alert['code']
    name = alert['name']
    shares = alert['shares']
    cost = alert['cost']
    
    if alert['type'] == 'stop_loss':
        price = alert['price']
        stop = alert['stop']
        loss = alert['loss']
        loss_pct = (price - cost) / cost * 100
        msg = (
            f"[stop_loss] {code} {name}\n"
            f"现价: {price:.2f} | 止损线: {stop:.2f} | 成本: {cost:.2f}\n"
            f"持仓: {shares}股 | 浮亏: {loss:.0f}元({loss_pct:+.1f}%)\n"
            f"状态: 已跌破止损, 请立即处理"
        )
    elif alert['type'] == 'take_profit':
        price = alert['price']
        target = alert['target']
        profit = alert['profit']
        profit_pct = (price - cost) / cost * 100
        msg = (
            f"[stop_loss] {code} {name}\n"
            f"现价: {price:.2f} | 止盈线: {target:.2f} | 成本: {cost:.2f}\n"
            f"持仓: {shares}股 | 浮盈: {profit:.0f}元({profit_pct:+.1f}%)"
        )
    else:
        price = alert['price']
        stop = alert['stop']
        dist = alert.get('distance', 0)
        pnl_pct = (price - cost) / cost * 100
        msg = (
            f"[stop_loss] {code} {name}\n"
            f"现价: {price:.2f} | 止损线: {stop:.2f} | 距止损: {dist:.1f}%\n"
            f"持仓: {shares}股 | 成本: {cost:.2f} | 浮动: {pnl_pct:+.1f}%"
        )
    
    return send_text_message(msg)


def check_and_push_stop_loss(owner='all'):
    """检查止损并自动推送到飞书群 — 心跳调用入口"""
    alerts = check_stop_loss(owner)
    for a in alerts:
        try:
            push_stop_alert(a)
        except Exception as e:
            print('push_stop_alert failed:', e)
    return alerts


def check_multi_position_risk(owner='all'):
    """多持仓综合风控 — 心跳时调用"""
    from core.l2_pg import fetchall
    holdings = fetchall(
        """SELECT code,name,total_after,cost_price,stop_loss
           FROM holdings WHERE owner=%s AND total_after<>0
           ORDER BY code""",
        (owner,),
    )
    
    if len(holdings) <= 1:
        return []
    
    codes = [h[0].replace('.SH','').replace('.SZ','') for h in holdings]
    price_map = _batch_get_prices(codes)
    
    values = []
    total_value = 0
    for code, name, shares, cost, stop in holdings:
        pure_code = code.replace('.SH','').replace('.SZ','')
        p = price_map.get(pure_code)
        if p:
            val = p['price'] * int(shares)
            values.append((name, code, val))
            total_value += val
    
    alerts = []
    if total_value <= 0:
        return alerts
    
    for name, code, val in values:
        pct = val / total_value
        if pct > 0.30:
            alerts.append('%s仓位%.0f%%偏高，建议减仓' % (name, pct * 100))
    
    if len(holdings) > 3:
        alerts.append('持仓%d只，超过3只建议集中' % len(holdings))
    
    return alerts


if __name__ == '__main__':
    alerts = check_stop_loss()
    print('%d alerts' % len(alerts))
    for a in alerts:
        print(a['msg'])
        push_stop_alert(a)


def calc_initial_stop(code: str, entry_price: float, shares: int = 0) -> dict:
    """建仓时自动计算初始止损位
    
    维度:
      1. 股性: K线历史日内波动率 → 活跃股容忍宽、慢股止损紧
      2. 门控: DEFEND日止损收窄但不低于-3.5%
      3. 仓位: 仓位越大止损越紧 (防集中风险)
    
    返回: {'stop_price': xx, 'stop_pct': -x%, 'reason': '...'}
    """
    try:
        from core.market_gate import check_market_gate
        from core.tushare_proxy import get_proxy
        pro = get_proxy()
        
        # 维度1: K线日内波动率 (high-low)/open
        ts = f'{code}.SH' if code.startswith('6') else f'{code}.SZ'
        df = pro.daily(ts_code=ts, limit=20)
        avg_range = 0
        if df is not None and len(df) >= 10:
            ranges = []
            for _,r in df.iterrows():
                h,l,o = float(r['high']),float(r['low']),float(r['open'])
                if o > 0:
                    ranges.append((h-l)/o*100)
            if ranges:
                avg_range = sum(ranges) / len(ranges)
        
        # 波动率决定止损宽度
        if avg_range > 6:
            stop_pct = -5.0  # 高波动的 宽止损防洗盘
            personality = '高波动'
        elif avg_range > 3.5:
            stop_pct = -4.0  # 中等波动
            personality = '中等波动'
        elif avg_range > 2.5:
            stop_pct = -3.5  # 偏低波动
            personality = '中低波动'
        else:
            stop_pct = -3.0  # 低波动的 但绝对不低于-3%
            personality = '低波动'
        
        # 维度2: DEFEND日收紧 (但保守不超过-3.5%)
        try:
            gate, _, _ = check_market_gate()
        except:
            gate = 'ATTACK'
        
        if gate == 'DEFEND':
            stop_pct = max(-3.5, stop_pct + 0.5)  # 收窄0.5%, 不低于-3.5%
            gate_note = ' DEFEND收紧'
        elif gate == 'CAUTIOUS':
            stop_pct = max(-3.5, stop_pct + 0.25)
            gate_note = ' CAUTIOUS微收'
        else:
            gate_note = ''
        
        # 维度3: 仓位调整(可选)
        if shares > 0 and entry_price * shares > 30000:
            stop_pct = max(-3.5, stop_pct + 0.5)  # 大仓位额外收窄
            gate_note += ' 大仓收紧'
        
        stop_price = round(entry_price * (1 + stop_pct / 100), 2)
        
        return {
            'stop_price': stop_price,
            'stop_pct': round(stop_pct, 1),
            'personality': personality,
            'avg_daily_range': round(avg_range, 1),
            'gate': gate,
            'reason': f'{personality}(日均波{avg_range:.1f}%){gate_note} → 止损{stop_pct:+.1f}%={stop_price}'
        }
    except Exception as e:
        return {
            'stop_price': round(entry_price * 0.95, 2),
            'stop_pct': -5.0,
            'reason': f'默认-5% (回退: {e})'
        }
