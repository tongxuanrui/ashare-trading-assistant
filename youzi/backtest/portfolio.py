# -*- coding: utf-8 -*-
"""
T+1 诚实回测器 —— 验证 5-10%/月 目标的唯一裁判。

A股真实约束全部建模：
  - T+1：entry 日开盘买，最早次日卖
  - 一字开盘(开盘价≥涨停价)买不进 → 信号作废，不顺延（不追）
  - 跌停开盘卖不出 → 顺延到下一日开盘
  - 停牌无K线 → 顺延
  - 成本：佣金 2.5bp×2 + 印花税 5bp(卖) + 滑点 10bp×2 ≈ 单程合计 ~25bp
反未来函数：信号由 tactics 用 ≤entry 前信息生成；引擎只按日期顺序撮合。
"""
import json
import uuid
import logging
from collections import defaultdict
from youzi.db import get_conn
from youzi.data import ashare

logger = logging.getLogger('youzi.backtest')

COMMISSION = 0.00025
STAMP = 0.0005
SLIPPAGE = 0.001

DEFAULTS = {
    'capital': 1_000_000.0,
    'max_concurrent': 2,      # 做减法：同时最多2只
    'per_trade': 0.5,         # 每笔用当前权益的50%
    'hold_days': 1,           # 默认次日开盘卖（开盘买→次日开盘卖）
    'stop_pct': 0.05,         # 持有期内收盘跌破-5% → 次日开盘强制走
    'stage_block': (),        # 例 ('退潮','冰点') 入场情绪闸门；空=不拦(分层统计)
}


class Bars:
    """daily_bars 内存索引: (date,code)->row, 日期导航。"""

    def __init__(self, conn, start, end):
        self.by_dc = {}
        cur = conn.execute(
            "SELECT trade_date,code,open,high,low,close,pre_close FROM daily_bars "
            "WHERE trade_date BETWEEN ? AND ?", (start, end))
        for r in cur:
            self.by_dc[(r[0], r[1])] = r
        self.days = sorted({k[0] for k in self.by_dc})
        self._idx = {d: i for i, d in enumerate(self.days)}

    def bar(self, date, code):
        return self.by_dc.get((date, code))

    def next_day(self, date):
        i = self._idx.get(date)
        if i is None or i + 1 >= len(self.days):
            return None
        return self.days[i + 1]

    def limit_prices(self, date, code):
        b = self.bar(date, code)
        if not b or not b[6]:
            return None, None
        pct = ashare.limit_pct(code) / 100.0
        up = round(b[6] * (1 + pct), 2)
        dn = round(b[6] * (1 - pct), 2)
        return up, dn


def run_backtest(signals: list, start: str, end: str, label='', **kw) -> dict:
    """signals: tactics.generate_all 的输出。返回统计 dict 并把成交写 tactic_trades。"""
    cfg = {**DEFAULTS, **kw}
    conn = get_conn()
    bars = Bars(conn, start, end)
    run_id = f"{label or 'run'}-{uuid.uuid4().hex[:8]}"

    sig_by_entry = defaultdict(list)
    for s in signals:
        if s['entry_date'] and start <= s['entry_date'] <= end:
            sig_by_entry[s['entry_date']].append(s)

    cash = cfg['capital']
    positions = []   # {code,name,tactic,stage,entry_date,entry_px,shares,cost,meta,stop_hit}
    trades = []
    equity_curve = []   # (date, equity)

    for d in bars.days:
        # ---- 1. 卖出（先卖腾仓位）----
        still = []
        for p in positions:
            b = bars.bar(d, p['code'])
            held_days = bars._idx[d] - bars._idx[p['entry_date']]
            due = held_days >= cfg['hold_days'] or p.get('stop_hit')
            if not due:
                still.append(p); continue
            if not b:                      # 停牌顺延
                still.append(p); continue
            up, dn = bars.limit_prices(d, p['code'])
            open_px = b[2]
            if dn and open_px <= dn + 0.005:   # 跌停开盘卖不出，顺延
                still.append(p); continue
            sell_px = open_px * (1 - SLIPPAGE)
            proceeds = p['shares'] * sell_px
            proceeds -= proceeds * (COMMISSION + STAMP)
            cash += proceeds
            ret = (proceeds - p['cost']) / p['cost'] * 100
            trades.append({**{k: p[k] for k in
                              ('code', 'name', 'tactic', 'stage', 'entry_date', 'meta')},
                           'signal_date': p['signal_date'],
                           'entry_price': p['entry_px'], 'exit_date': d,
                           'exit_price': round(sell_px, 3), 'ret_pct': round(ret, 3),
                           'exit_reason': 'stop' if p.get('stop_hit') else 'normal'})
        positions = still

        # ---- 2. 买入 ----
        for s in sig_by_entry.get(d, []):
            if len(positions) >= cfg['max_concurrent']:
                break
            if any(p['code'] == s['code'] for p in positions):
                continue
            if cfg['stage_block'] and s['stage'] in cfg['stage_block']:
                continue
            b = bars.bar(d, s['code'])
            if not b or not b[2]:
                continue
            up, dn = bars.limit_prices(d, s['code'])
            open_px = b[2]
            if up and open_px >= up - 0.005:   # 一字开盘买不进 → 放弃
                continue
            equity_now = cash + sum(
                pp['shares'] * (bars.bar(d, pp['code'])[5] if bars.bar(d, pp['code']) else pp['entry_px'])
                for pp in positions)
            budget = min(cash, equity_now * cfg['per_trade'])
            buy_px = open_px * (1 + SLIPPAGE)
            shares = int(budget / (buy_px * 100)) * 100
            if shares <= 0:
                continue
            cost = shares * buy_px
            cost += cost * COMMISSION
            if cost > cash:
                continue
            cash -= cost
            positions.append({'code': s['code'], 'name': s['name'], 'tactic': s['tactic'],
                              'stage': s['stage'], 'signal_date': s['signal_date'],
                              'entry_date': d, 'entry_px': round(buy_px, 3),
                              'shares': shares, 'cost': cost, 'meta': s['meta']})

        # ---- 3. 止损检查（收盘价跌破 → 标记次日开盘强制卖）----
        for p in positions:
            b = bars.bar(d, p['code'])
            if b and b[5] and b[5] < p['entry_px'] * (1 - cfg['stop_pct']):
                p['stop_hit'] = True

        # ---- 4. 逐日权益 ----
        equity = cash
        for p in positions:
            b = bars.bar(d, p['code'])
            equity += p['shares'] * (b[5] if b and b[5] else p['entry_px'])
        equity_curve.append((d, round(equity, 2)))

    # 期末强平（按最后收盘价，仅为结算完整性）
    last_d = bars.days[-1] if bars.days else None
    for p in positions:
        b = bars.bar(last_d, p['code'])
        px = (b[5] if b and b[5] else p['entry_px'])
        proceeds = p['shares'] * px * (1 - COMMISSION - STAMP)
        cash += proceeds
        ret = (proceeds - p['cost']) / p['cost'] * 100
        trades.append({**{k: p[k] for k in
                          ('code', 'name', 'tactic', 'stage', 'entry_date', 'meta')},
                       'signal_date': p['signal_date'],
                       'entry_price': p['entry_px'], 'exit_date': last_d,
                       'exit_price': round(px, 3), 'ret_pct': round(ret, 3),
                       'exit_reason': 'forced'})

    # 落库
    for t in trades:
        conn.execute("""INSERT INTO tactic_trades
            (run_id,tactic,signal_date,code,name,entry_date,entry_price,
             exit_date,exit_price,ret_pct,exit_reason,stage,meta)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, t['tactic'], t['signal_date'], t['code'], t['name'],
             t['entry_date'], t['entry_price'], t['exit_date'], t['exit_price'],
             t['ret_pct'], t['exit_reason'], t['stage'], t['meta']))
    conn.commit(); conn.close()

    return {'run_id': run_id, 'cfg': {k: v for k, v in cfg.items()},
            'trades': trades, 'equity_curve': equity_curve,
            'final_equity': round(cash, 2)}
