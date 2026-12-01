"""
持仓风控引擎 v2 — 分级预警+卖出分级
新增: 主力偷偷流出检测 / 趋势变化跟踪 / 分级响应
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sqlite3
from core.l2_pg import connect_compat
from datetime import datetime
from core.tushare_client import ts_call
from core.tushare_proxy import get_proxy

def assess_holding_v2(code, cost, stop_loss, shares):
    """
    返回:
      signal: GREEN/YELLOW/ORANGE/RED
      action: 持有/减1/3/减半/全出
      reasons: 详细判断
    """
    bare = code[:6]
    full_code = code if '.' in code else (bare + ('.SH' if bare.startswith(('6','9')) else '.SZ'))
    td = datetime.now().strftime('%Y-%m-%d')
    reasons = []; alerts = []; detail = {}
    
    # 1. 基础数据
    rt = ts_call('rt_k', ts_code=full_code, timeout=3)
    live = float(rt.iloc[0]['close']); pre = float(rt.iloc[0]['pre_close'])
    pnl_pct = (live - cost) / cost * 100; sl_dist = (live - stop_loss) / stop_loss * 100
    detail['price'] = live; detail['pnl_pct'] = pnl_pct
    
    # === 硬止损: 不可协商 ===
    if live <= stop_loss:
        return 'RED', '全出', [f'🔴 触发止损 {live:.2f}<={stop_loss} | 亏{(cost-live)*shares:.0f}元'], detail
    
    # === L2分析: 三层时间窗口 ===
    try:
        db = connect_compat()
        
        # 全量超大单
        bb = db.execute(f"SELECT coalesce(sum(trade_price*trade_volume/10000),0) FROM l2_trans WHERE code='{bare}' AND trade_date='{td}' AND buy_no>sell_no AND trade_volume>=50000").fetchone()[0]
        bs = db.execute(f"SELECT coalesce(sum(trade_price*trade_volume/10000),0) FROM l2_trans WHERE code='{bare}' AND trade_date='{td}' AND buy_no<sell_no AND trade_volume>=50000").fetchone()[0]
        
        # 最近30分钟
        now = datetime.now(); t30 = int(now.strftime('%H%M%S000')) - 3000000
        bb30 = db.execute(f"SELECT coalesce(sum(trade_price*trade_volume/10000),0) FROM l2_trans WHERE code='{bare}' AND trade_date='{td}' AND trade_time>='{t30}' AND buy_no>sell_no AND trade_volume>=50000").fetchone()[0]
        bs30 = db.execute(f"SELECT coalesce(sum(trade_price*trade_volume/10000),0) FROM l2_trans WHERE code='{bare}' AND trade_date='{td}' AND trade_time>='{t30}' AND buy_no<sell_no AND trade_volume>=50000").fetchone()[0]
        
        # 拆单检测
        from core.split_detector import detect_order_splitting
        split = detect_order_splitting(bare, td)
        
        db.close()
        
        all_net = (bb - bs) / 1e4; recent_net = (bb30 - bs30) / 1e4
        detail['all_net'] = all_net; detail['recent_net'] = recent_net
        detail['split_label'] = split.get('label', '?')
        
        #--- 偷偷流出检测 ---
        stealth_warning = False
        if split.get('splitting') and '卖出' in str(split.get('label', '')):
            alerts.append(f'⚠ 拆单卖出信号! {split.get("label")}')
            stealth_warning = True
        if recent_net < -0.5 and all_net > 0:
            alerts.append(f'⚠ 最近30分钟翻空! 超大单{recent_net:+.1f}亿(全天{all_net:+.1f}亿)')
            stealth_warning = True
        if all_net < -2 and abs(recent_net) > abs(all_net) * 0.5:
            alerts.append(f'⚠ 加速流出! 全天{all_net:+.1f}亿 最近{recent_net:+.1f}亿')
            stealth_warning = True
        
        #--- 洗盘vs出货判断 ---
        day_pct = (live - pre) / pre * 100
        washout = False
        if day_pct < -2 and all_net > 0.5 and recent_net > -0.2:
            reasons.append(f'价格跌{day_pct:.1f}%但超大单在买{all_net:+.1f}亿 -> 洗盘吸筹')
            washout = True
        elif day_pct < -2 and all_net < -1:
            alerts.append(f'价跌{day_pct:.1f}%+超大单净卖{all_net:.1f}亿 -> 真出货!')
        elif day_pct < 0 and all_net < -0.5 and recent_net < 0:
            alerts.append(f'价微跌+持续卖 注意')
        elif day_pct < 0 and all_net > 1:
            reasons.append(f'正常回调 大单仍在买{all_net:+.1f}亿')
        
        #--- 正常L2判断 ---
        if all_net > 1 and recent_net > 0 and not stealth_warning:
            reasons.append(f'✓ 机构在买 全天{all_net:+.1f}亿 最近{recent_net:+.1f}亿')
        elif all_net > 0 and recent_net > 0:
            reasons.append(f'L2偏买 全天{all_net:+.1f}亿')
        elif all_net < -3:
            alerts.append(f'🔴 全天大单净卖{all_net:.1f}亿 机构在跑')
        elif all_net < 0:
            reasons.append(f'L2偏卖{all_net:+.1f}亿')
        else:
            reasons.append(f'L2平衡{all_net:+.1f}亿')
    except:
        reasons.append('L2不可用')
    
    # === MA技术面 ===
    try:
        pro = get_proxy()
        df = pro.daily(ts_code=full_code, limit=60)
        df = df.sort_values('trade_date')
        cls = [float(r['close']) for _, r in df.iterrows()]
        ma20 = sum(cls[-20:]) / 20; pma20 = (live - ma20) / ma20 * 100
        detail['ma20'] = ma20; detail['pma20'] = pma20
        
        if -3 < pma20 < 5: reasons.append(f'✓ MA20贴线{pma20:+.0f}% 健康')
        elif pma20 > 12: alerts.append(f'⚠ MA20偏离{pma20:.0f}% 超买回调风险')
        elif pma20 < -5: alerts.append(f'⚠ MA20破位{pma20:.0f}%')
        else: reasons.append(f'MA20{pma20:+.0f}%')
    except: pass
    
    # === 日内表现 ===
    day_pct = (live - pre) / pre * 100
    detail['day_pct'] = day_pct
    if day_pct > 5: alerts.append(f'今日+{day_pct:.1f}% 冲高获利盘重')
    elif day_pct > 0: reasons.append(f'今日+{day_pct:.1f}%')
    elif day_pct < -3: alerts.append(f'今日{day_pct:.1f}% 跌幅较大')
    else: reasons.append(f'今日{day_pct:.1f}%')
    
    # === 距止损 ===
    if sl_dist < 2: alerts.append(f'🔴 距止损仅{sl_dist:.1f}%!')
    elif sl_dist < 5: reasons.append(f'止损缓冲{sl_dist:.0f}%')
    else: reasons.append(f'距止损{sl_dist:.0f}%安全')
    
    # === 综合判定 ===
    # alerts权重 > reasons
    if live <= stop_loss:
        signal, action = 'RED', '全出(止损)'
    elif stealth_warning and len(alerts) >= 2:
        signal, action = 'RED', '全出(拆单+流出双重信号)'
    elif stealth_warning:
        signal, action = 'ORANGE', '减半仓(偷偷流出迹象)'
    elif len(alerts) >= 3:
        signal, action = 'RED', '全出(多项警告)'
    elif len(alerts) >= 2:
        signal, action = 'ORANGE', '减2/3仓(多项风险)'
    elif len(alerts) == 1:
        signal, action = 'YELLOW', '减1/3仓(单项风险)'
    elif all_net > 1 and day_pct > -2 and pnl_pct > -3:
        signal, action = 'GREEN', '继续持有'
    else:
        signal, action = 'YELLOW', '持有观察'
    
    detail['reasons'] = reasons
    detail['alerts'] = alerts
    
    # === 移动止盈(GREEN) ===
    trail_stop = None
    if signal == 'GREEN' and pnl_pct > 0 and datetime.now().hour >= 10:
        trail_stop = live * 0.99
        detail['trail_stop'] = trail_stop
        reasons.append(f'移动止盈: 回撤1%={trail_stop:.2f}触发卖')
    
    return signal, action, reasons, alerts, detail


if __name__ == '__main__':
    print("=== 回测: 今天如果用了引擎会怎样 ===\n")
    
    # 模拟上午三个时点的航天电子
    scenarios = [
        ('航天电子(9:40早盘)', '600879.SH', 20.9, 19.8, 'L2-0.2亿刚开始'),
        ('航天电子(10:50恶化)', '600879.SH', 20.9, 19.8, 'L2-0.9亿卖压加大'),
        ('北方稀土(9:40)', '600111.SH', 51.5, 48, 'L2+3.7亿在买'),
        ('工业富联(10:50)', '601138.SH', 76, 71, 'L2-8亿翻空'),
    ]
    
    for label, code, cost, sl, desc in scenarios:
        s, act, reasons, alerts, dt = assess_holding_v2(code, cost, sl, 100)
        print(f"{label} [{desc}]")
        print(f"  信号: {s} → {act}")
        for r in reasons: print(f"  {r}")
        for a in alerts: print(f"  {a}")
        print()
