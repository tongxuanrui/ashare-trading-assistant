# -*- coding: utf-8 -*-
"""
择时引擎 v2.0 — 买卖点位系统
新增: 支撑/压力位计算, 分批建仓价, 止损止盈价, 30天历史验证
"""
import sqlite3, json
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from collections import defaultdict

DB_PATH = './data/openclaw.db'

# ===========================
# 1. 支撑位 & 压力位计算
# ===========================

def compute_levels(closes: List[float], lows: List[float], highs: List[float],
                   current_price: float) -> Dict:
    """
    纯函数: 从K线序列(时间正序)计算支撑/压力位。不连DB, 便于单元测试。

    修复 v2.1 (BUG-1): 支撑与压力**对称**处理 ——
      支撑必须 < 现价(取下方候选中最高者), 压力必须 > 现价(取上方候选中最低者)。
    原实现 support=max(ma60,recent_low,...) 未约束 <现价,
    下跌趋势股(现价<MA60)会把 MA60 当"支撑"(实为压力), 进而让
    intraday_buy_point 的 dist_to_support 变负、误判 STRONG_BUY(接飞刀)。
    """
    if not closes:
        return {'support': round(current_price*0.92, 2), 'resistance': round(current_price*1.08, 2),
                'recent_low': 0, 'recent_high': 0, 'ma20': 0, 'ma60': 0}
    ma20 = sum(closes[-20:]) / min(len(closes), 20)
    ma60 = sum(closes[-60:]) / min(len(closes), 60)
    recent_low = min(lows[-20:]) if len(lows) >= 20 else min(lows)
    recent_high = max(highs[-20:]) if len(highs) >= 20 else max(highs)

    # 支撑: 只取现价下方候选, 取最高者(最近支撑); 无则 -8% 兜底
    support_cands = [x for x in (ma60, ma20, recent_low) if 0 < x < current_price]
    support = max(support_cands) if support_cands else current_price * 0.92

    # 压力: 只取现价上方候选, 取最低者(最近压力); 无则 +8% 兜底
    resist_cands = [x for x in (ma20, recent_high) if x > current_price]
    resist_cands.append(current_price * 1.08)
    resistance = min(resist_cands)

    return {'support': round(support, 2), 'resistance': round(resistance, 2),
            'recent_low': round(recent_low, 2), 'recent_high': round(recent_high, 2),
            'ma20': round(ma20, 2), 'ma60': round(ma60, 2)}


def calc_support_resistance(code: str, current_price: float, lookback_days: int = 60) -> Dict:
    """基于日K线真实高低点 + MA20/MA60 计算支撑压力位(查DB → compute_levels)"""
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    rows = db.execute("""
        SELECT trade_date, high, low, close FROM cache_daily
        WHERE code=? ORDER BY trade_date DESC LIMIT ?
    """, (code, lookback_days)).fetchall()
    db.close()
    if len(rows) < 10:
        return {'support': round(current_price*0.95,2), 'resistance': round(current_price*1.05,2),
                'recent_low': 0, 'recent_high': 0, 'ma20': 0, 'ma60': 0}
    rs = list(reversed(rows))
    closes = [r['close'] for r in rs]
    lows = [r['low'] for r in rs]
    highs = [r['high'] for r in rs]
    return compute_levels(closes, lows, highs, current_price)


def calc_ma_support(code: str, current_price: float) -> Dict:
    """MA20/MA60支撑"""
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    
    rows = db.execute("""
        SELECT close FROM cache_daily WHERE code=? ORDER BY trade_date DESC LIMIT 60
    """, (code,)).fetchall()
    db.close()
    
    if len(rows) < 20:
        return {'ma20': 0, 'ma60': 0, 'support': 0}
    
    cls = [r['close'] for r in reversed(rows)]
    ma20 = sum(cls[-20:]) / 20
    ma60 = sum(cls[-60:]) / 60 if len(cls) >= 60 else ma20
    
    return {
        'ma20': round(ma20, 2),
        'ma60': round(ma60, 2),
        'pma20': round((current_price - ma20) / ma20 * 100, 2),
        'support': round(ma60, 2),  # MA60是中期强支撑
    }


# ===========================
# 2. 买卖价位生成
# ===========================

def generate_trade_levels(code: str, current_price: float, cost_price: float = 0) -> Dict:
    """
    生成完整交易计划: 建仓价+止损价+止盈价+做T价
    建仓价基于支撑距离个体化, 不再统一-1%
    """
    sr = calc_support_resistance(code, current_price)
    ma = calc_ma_support(code, current_price)
    
    # 支撑位整合
    support_candidates = []
    for s in [sr['support'], sr['recent_low'], ma.get('ma60', 0)]:
        if s > 0 and s < current_price:
            support_candidates.append(s)
    hard_support = max(support_candidates) if support_candidates else current_price * 0.92
    
    # 压力位整合
    resist_candidates = []
    for r in [sr['resistance'], sr['recent_high'], ma.get('ma20', 0)]:
        if r > current_price:
            resist_candidates.append(r)
    hard_resistance = min(resist_candidates) if resist_candidates else current_price * 1.08
    
    # 支撑距离(%)
    dist_to_support = (current_price - hard_support) / current_price * 100
    dist_to_resist = (hard_resistance - current_price) / current_price * 100
    
    plan = {
        'current': current_price,
        'support': round(hard_support, 2),
        'resistance': round(hard_resistance, 2),
        'dist_support': round(dist_to_support, 1),
        'dist_resist': round(dist_to_resist, 1),
        'suggest': {},
    }
    
    # === 建仓价: 基于支撑距离个性化 ===
    if dist_to_support <= 2:
        plan['entry'] = {
            'aggressive': round(current_price, 2),
            'normal': round(hard_support * 1.005, 2),
            'defensive': round(hard_support * 1.001, 2),
        }
    elif dist_to_support <= 5:
        plan['entry'] = {
            'aggressive': round(current_price * 0.99, 2),
            'normal': round(max(current_price * 0.97, hard_support * 1.003), 2),
            'defensive': round(hard_support * 1.002, 2),
        }
    elif dist_to_support <= 10:
        plan['entry'] = {
            'aggressive': round(current_price * 0.985, 2),
            'normal': round(current_price * 0.96, 2),
            'defensive': round(max(current_price * 0.94, hard_support * 1.003), 2),
        }
    else:
        plan['entry'] = {
            'aggressive': round(current_price * 0.98, 2),
            'normal': round(current_price * 0.95, 2),
            'defensive': round(max(current_price * 0.92, hard_support * 1.005), 2),
        }
    
    buy_at = plan['entry']['normal']
    
    # === 止损价 ===
    stop_hard = round(cost_price * 0.95, 2) if cost_price > 0 else round(buy_at * 0.95, 2)
    stop_support = round(hard_support * 0.975, 2)
    plan['stop'] = {
        'hard': stop_hard,
        'support': stop_support,
        'recommend': max(stop_hard, stop_support),
    }
    
    # === 止盈价: 基于压力位(目标按递增排序, 修复 target2<target1) ===
    if dist_to_resist <= 5:
        raw_targets = [hard_resistance, hard_resistance * 0.995]
    else:
        raw_targets = [current_price * 1.03, current_price * 1.06, hard_resistance * 0.995]
    targets = sorted({round(t, 2) for t in raw_targets if t > current_price})
    if not targets:
        targets = [round(current_price * 1.03, 2), round(current_price * 1.06, 2)]

    plan['profit'] = {
        'target1': targets[0],
        'target2': targets[1] if len(targets) > 1 else targets[0],
        'target3': targets[-1],
    }
    
    # === 做T价 ===
    plan['t_entry'] = round(max(current_price * 0.985, hard_support * 1.003), 2)
    plan['t_exit'] = round(min(current_price * 1.015, hard_resistance * 0.995), 2)
    
    # === 建议汇总 ===
    stop_at = plan['stop']['recommend']
    profit_at = plan['profit']['target2']
    risk = buy_at - stop_at
    reward = profit_at - buy_at
    rr = round(reward / risk, 1) if risk > 0 else 0.0  # 止损>=买入价 → 计划无效, rr=0
    
    plan['suggest'] = {
        'buy_at': buy_at,
        'stop_at': stop_at,
        'profit_at': profit_at,
        'risk_reward': rr,
        'dist_support': round(dist_to_support, 1),
    }
    
    return plan


# ===========================
# 3. 日内买点检测（L2微观结构）
# ===========================

def intraday_buy_point(code: str, date: str = None) -> Dict:
    """
    盘中买点: 价格跌到支撑位 + L2反转流入 = 买点
    """
    if date is None:
        date = datetime.now().strftime('%Y-%m-%d')
    
    bare = code.replace('.SH','').replace('.SZ','')
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    
    # 获取当前价格 + 支撑位
    cur_price = db.execute("SELECT close FROM rt_k_cache WHERE code=? ORDER BY ts DESC LIMIT 1", (code,)).fetchone()
    if not cur_price:
        db.close(); return {'signal': 'NO_RT_DATA'}
    cur_price = cur_price['close']
    db.close()
    
    # 支撑位
    sr = calc_support_resistance(code, cur_price)
    support = sr['support']
    
    # 最近30分钟L2
    from core.l2_pg import fetchall_dict
    waves = fetchall_dict("""
        SELECT substring(replace(trade_time,':','') from 1 for 4)||'0' as bucket,
               SUM(CASE WHEN bs_flag='B' THEN trade_price*trade_volume ELSE 0 END) -
               SUM(CASE WHEN bs_flag='S' THEN trade_price*trade_volume ELSE 0 END) as net,
               SUM(CASE WHEN bs_flag='B' AND trade_price*trade_volume>=1000000 THEN trade_price*trade_volume ELSE 0 END) -
               SUM(CASE WHEN bs_flag='S' AND trade_price*trade_volume>=1000000 THEN trade_price*trade_volume ELSE 0 END) as big_net
        FROM l2_trans WHERE code=%s AND trade_date=%s
        GROUP BY bucket ORDER BY bucket DESC LIMIT 3
    """, (bare, date))
    
    if not waves:
        return {'signal': 'NO_L2_DATA'}
    
    nets = [w['net'] or 0 for w in reversed(waves)]
    bigs = [w['big_net'] or 0 for w in reversed(waves)]
    # 不足3个时间桶时左侧补0, 保证 nets[2]/bigs[2]=最近桶不越界(早盘数据少时不崩)
    while len(nets) < 3:
        nets.insert(0, 0)
        bigs.insert(0, 0)

    # 判断买点
    dist_to_support = (cur_price - support) / support * 100 if support > 0 else 100
    
    # 场景1: 价格逼近支撑 + L2反转流入
    if dist_to_support < 3 and nets[2] > 0:
        return {
            'signal': 'STRONG_BUY',
            'confidence': 85,
            'reason': f'距支撑{dist_to_support:.1f}%({support}) + L2流入{nets[2]/1e4:+.0f}万',
            'action': f'挂单{support*1.005:.2f}附近',
        }
    
    # 场景2: 价格在支撑附近 + 前段流出后段流入(资金逆转)
    if dist_to_support < 5 and nets[0] < 0 and nets[1] < 0 and nets[2] > 0:
        return {
            'signal': 'BUY',
            'confidence': 70,
            'reason': f'距支撑{dist_to_support:.1f}% + 资金逆转({nets[2]/1e4:+.0f}万)',
            'action': f'现价{cur_price}可入,止损{support*0.97:.2f}',
        }
    
    # 场景3: 价格远离支撑但L2强势(追涨)
    if dist_to_support > 5 and nets[2] > 5000000 and bigs[2] > 3000000:
        return {
            'signal': 'CHASE',
            'confidence': 60,
            'reason': f'L2强势流入{nets[2]/1e4:+.0f}万(大单{bigs[2]/1e4:+.0f}万)',
            'action': f'追涨{cur_price},止损-3%',
        }
    
    return {
        'signal': 'WAIT',
        'confidence': 30,
        'reason': f'距支撑{dist_to_support:.1f}%,无明确买点',
    }


# ===========================
# 4. 历史验证
# ===========================

def backtest_levels(code: str, dates: List[str], require_l2: bool = True):
    """30天历史买卖点验证, 可选L2过滤"""
    from clickhouse_driver import Client
    ch = Client(host='localhost', port=9000, user='hisdata127', password='', database='share')
    bare = code.replace('.SH','').replace('.SZ','')
    
    results = []
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    
    for td in dates:
        cls = db.execute("SELECT close FROM cache_daily WHERE code=? AND trade_date=?", (code, td)).fetchone()
        if not cls: continue
        cur = cls['close']
        
        # L2过滤: 只在大单净流入日买入
        if require_l2:
            try:
                l2 = ch.execute(f"""
                    SELECT sumIf(TradePrice*TradeVolume, BuyNo>SellNo AND TradePrice*TradeVolume>=1e6)
                         - sumIf(TradePrice*TradeVolume, BuyNo<SellNo AND TradePrice*TradeVolume>=1e6)
                    FROM trans WHERE SecurityID='{bare}' AND TradeDate='{td}'
                """)
                big_net = float(l2[0][0] or 0) if l2 and l2[0] else 0
                if big_net < 100000:  # 大单净卖或平衡,跳过
                    continue
            except: pass
        
        plan = generate_trade_levels(code, cur)
        next_td = db.execute("SELECT trade_date, close, low, high FROM cache_daily WHERE code=? AND trade_date>? ORDER BY trade_date LIMIT 1", (code, td)).fetchone()
        if not next_td: continue
        
        actual = next_td['close']
        result_1d = (actual - cur) / cur * 100
        hit_stop = next_td['low'] <= plan['stop']['recommend']
        hit_target = next_td['high'] >= plan['profit']['target1']
        
        results.append({
            'date': td, 'buy': cur, 'sell': actual,
            'result_1d': round(result_1d, 2),
            'stop': plan['stop']['recommend'], 'target': plan['profit']['target2'],
            'hit_stop': hit_stop, 'hit_target': hit_target,
            'support': plan['support'], 'resistance': plan['resistance'],
        })
    
    db.close(); ch.disconnect()
    return results


# ===========================
# 5. 统一输出
# ===========================

def full_timing_report(code: str, current_price: float, cost_price: float = 0) -> Dict:
    """完整择时报告"""
    plan = generate_trade_levels(code, current_price, cost_price)
    ma = calc_ma_support(code, current_price)
    
    # 写日志
    try:
        db = sqlite3.connect(DB_PATH, timeout=10)
        db.execute("""
            INSERT INTO analysis_log (ts, analysis_type, stock_code, stock_name,
                scoring_detail, conclusion, confidence)
            VALUES (?, 'timing', ?, ?, ?, ?, ?)
        """, (
            datetime.now().isoformat(), code, '',
            json.dumps({
                'support': plan['support'], 'resistance': plan['resistance'],
                'entry': plan['entry'], 'stop': plan['stop'],
                'profit': plan['profit'], 'suggest': plan['suggest'],
                'ma20': ma.get('ma20', 0), 'ma60': ma.get('ma60', 0),
            }, ensure_ascii=False),
            f"建仓{plan['suggest']['buy_at']}止损{plan['suggest']['stop_at']}止盈{plan['suggest']['profit_at']}",
            75
        ))
        db.commit(); db.close()
    except: pass
    
    return {
        'plan': plan,
        'ma': ma,
        'summary': f"买入{plan['suggest']['buy_at']} | 止损{plan['suggest']['stop_at']}(风险{plan['suggest']['risk_reward']}倍) | 止盈{plan['suggest']['profit_at']}"
    }


if __name__ == '__main__':
    print("=== 择时引擎 v2.0 ===")

    # --- 纯函数单测(不连DB): 验证支撑位修复 BUG-1 ---
    print("\n[单测] compute_levels 支撑位对称性:")
    down_closes = [150 - i*0.8 for i in range(60)]      # 下跌趋势 现价<MA60
    lv = compute_levels(down_closes, [c-1 for c in down_closes], [c+1 for c in down_closes], 100.0)
    print(f"  下跌趋势 现价100: support={lv['support']} resistance={lv['resistance']} (MA60={lv['ma60']})")
    assert lv['support'] < 100.0, "支撑位必须低于现价"
    assert lv['resistance'] > 100.0, "压力位必须高于现价"
    up_closes = [80 + i*0.5 for i in range(60)]         # 上涨趋势
    lv2 = compute_levels(up_closes, [c-1 for c in up_closes], [c+1 for c in up_closes], 110.0)
    print(f"  上涨趋势 现价110: support={lv2['support']} resistance={lv2['resistance']}")
    assert lv2['support'] < 110.0 < lv2['resistance']
    lv3 = compute_levels([], [], [], 50.0)              # 空数据兜底
    assert lv3['support'] < 50.0 < lv3['resistance']
    print("  [PASS] 支撑<现价<压力, 三场景通过")

    # 30天回测: 每只池子股的历史买卖点验证
    test_codes = ['002896.SZ', '000938.SZ', '300339.SZ']
    
    db = sqlite3.connect(DB_PATH, timeout=10)
    dates = [r[0] for r in db.execute("SELECT DISTINCT trade_date FROM cache_daily ORDER BY trade_date DESC LIMIT 30").fetchall()]
    dates = sorted(dates)
    
    total = 0; wins = 0; loss = 0
    for code in test_codes:
        bt = backtest_levels(code, dates[-25:-5])  # 跳过最后5天
        for b in bt:
            total += 1
            if b['result_1d'] > 0: wins += 1
            else: loss += 1
            tag = 'WIN' if b['result_1d'] > 0 else 'LOSE'
            stop_tag = 'STOP' if b['hit_stop'] else ''
            target_tag = 'TARGET' if b['hit_target'] else ''
            print(f"  {b['date']} {code}: buy{b['buy']:.1f}->sell{b['sell']:.1f}({b['result_1d']:+.1f}%) stop{b['stop']:.1f} target{b['target']:.1f} {tag}{stop_tag}{target_tag}")
    
    print(f"\ntotal: {total} signals, winrate {wins/max(1,total)*100:.0f}%(+{wins}/-{loss})")
    db.close()
    print("\n=== done ===")
