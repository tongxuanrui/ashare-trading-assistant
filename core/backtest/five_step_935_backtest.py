# -*- coding: utf-8 -*-
"""
五步法(早盘9:35选股) 历史回测

规则来源(用户提供):
  1. 量比 > 3
  2. 涨幅 1% - 5%
  3. 换手率 3% - 8%
  4. 股价站稳分时均价线
  5. 走势稳步推升

数据源:
  - CH(ClickHouse) 逐笔L2 -> 5分钟线还原9:35快照 (2026-02-02 ~ 2026-08-21)
  - tushare daily (pre_close/open/close) + daily_basic (float_share/turnover_rate/volume_ratio)

口径(零歧义定义):
  - 9:35快照 = 9:25集合竞价bar + 9:30bar(9:30-9:35) 的累计量/额
  - price_at_935 = 9:30 bar 的 close (9:30-9:35最后成交价)
  - 量比 = 今日累计量(9:25+9:30) / 过去5交易日同期累计量均值
  - 涨幅 = price_at_935 / pre_close - 1
  - 换手率(9:35累计) = 累计量 / 流通股本
  - 分时均价线 = 累计额 / 累计量 (VWAP到9:35)
  - 稳步推升 = 9:30bar close>=open 且 close>=(high+low)/2
  - 退出: T+1 (次日开盘 / 次日收盘)，另记当日收盘(仅供对照,T+1不可卖)
"""
import warnings, json, os, time, sys
warnings.filterwarnings('ignore')
sys.path.insert(0, r'.')

import pandas as pd
import numpy as np

from core import l2_pg
from core.ch_query_gateway import fetch_five_minute_bars
from core.tushare_client import ts_call

CACHE_DIR = r'./data/backtest_cache'
os.makedirs(CACHE_DIR, exist_ok=True)
START, END = '20260202', '20260821'  # tushare YYYYMMDD

def to_iso(d):
    return f"{d[:4]}-{d[4:6]}-{d[6:]}"


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def get_trading_days():
    df = ts_call('trade_cal', exchange='SSE', start_date=START, end_date=END, is_open='1')
    days = sorted(df['cal_date'].tolist())
    return days


def get_pool_codes():
    rows = l2_pg.fetchall("SELECT code, name FROM pool_locked_codes WHERE enabled ORDER BY code")
    return [(r[0], r[1]) for r in rows]


def load_ch_bars(codes, days):
    cache = os.path.join(CACHE_DIR, 'ch_5min_bars.json')
    if os.path.exists(cache):
        log(f"加载CH缓存 {cache}")
        with open(cache, 'r', encoding='utf-8') as f:
            return json.load(f)
    log(f"开始CH 5分钟线聚合: {len(codes)}只 x {len(days)}天")
    bars = {}
    for i, d in enumerate(days):
        t0 = time.time()
        d_iso = to_iso(d)
        res = fetch_five_minute_bars(codes, [d_iso])
        for c, bydate in res.items():
            bars.setdefault(c, {})[d] = bydate.get(d_iso, [])
        dt = time.time() - t0
        if (i + 1) % 10 == 0 or dt > 15:
            log(f"  CH {d} done {i+1}/{len(days)} ({dt:.1f}s)")
    with open(cache, 'w', encoding='utf-8') as f:
        json.dump(bars, f, ensure_ascii=False, default=str)
    log(f"CH聚合完成 -> {cache}")
    return bars


def load_tushare(codes):
    dcache = os.path.join(CACHE_DIR, 'tushare_daily.json')
    bcache = os.path.join(CACHE_DIR, 'tushare_dailybasic.json')
    if os.path.exists(dcache) and os.path.exists(bcache):
        log("加载tushare缓存")
        with open(dcache, 'r', encoding='utf-8') as f:
            daily = json.load(f)
        with open(bcache, 'r', encoding='utf-8') as f:
            basic = json.load(f)
        return daily, basic
    daily, basic = {}, {}
    codes_list = [c for c, _ in codes]
    for i, code in enumerate(codes_list):
        for attempt in range(3):
            try:
                d = ts_call('daily', ts_code=code + ('.SH' if code[0] == '6' else '.SZ'),
                            start_date=START, end_date=END, use_cache=False)
                if d is not None and len(d):
                    daily[code] = d.to_dict('records')
                time.sleep(0.2)
                break
            except Exception as e:
                log(f"  daily {code} retry {attempt}: {str(e)[:80]}")
                time.sleep(2)
        for attempt in range(3):
            try:
                b = ts_call('daily_basic',
                            ts_code=code + ('.SH' if code[0] == '6' else '.SZ'),
                            start_date=START, end_date=END, use_cache=False,
                            fields='ts_code,trade_date,close,turnover_rate,volume_ratio,float_share,circ_mv')
                if b is not None and len(b):
                    basic[code] = b.to_dict('records')
                time.sleep(0.3)
                break
            except Exception as e:
                log(f"  basic {code} retry {attempt}: {str(e)[:80]}")
                time.sleep(2)
        if (i + 1) % 20 == 0:
            log(f"  tushare {i+1}/{len(codes_list)}")
    with open(dcache, 'w', encoding='utf-8') as f:
        json.dump(daily, f, ensure_ascii=False)
    with open(bcache, 'w', encoding='utf-8') as f:
        json.dump(basic, f, ensure_ascii=False)
    log("tushare拉取完成")
    return daily, basic


def parse_time(t):
    s = str(t)
    return s[11:16] if ' ' in s else s


def first_ten_minutes(bars_day):
    """返回9:25竞价bar + 9:30bar，以及当日15:00收盘bar"""
    by_label = {}
    for b in bars_day:
        by_label[parse_time(b['time'])] = b
    return by_label


def main():
    codes = get_pool_codes()
    log(f"固定池 {len(codes)} 只")
    days = get_trading_days()
    days = [d for d in days if START <= d <= END]
    log(f"交易日 {len(days)} 天: {days[0]} ~ {days[-1]}")

    bars = load_ch_bars([c for c, _ in codes], days)
    daily, basic = load_tushare(codes)

    # 预构建 tushare 查询索引
    daily_idx = {}   # (code, date) -> dict
    basic_idx = {}   # (code, date) -> dict
    for code, recs in daily.items():
        for r in recs:
            daily_idx[(code, r['trade_date'])] = r
    for code, recs in basic.items():
        for r in recs:
            basic_idx[(code, r['trade_date'])] = r

    # 构建每只股票按日期排序的daily序列(用于次日open/close)
    next_day_map = {}
    for code, recs in daily.items():
        recs_sorted = sorted(recs, key=lambda r: r['trade_date'])
        for i, r in enumerate(recs_sorted):
            if i + 1 < len(recs_sorted):
                next_day_map[(code, r['trade_date'])] = recs_sorted[i + 1]

    cond_counts = {'量比>3': 0, '涨幅1-5%': 0, '换手3-8%(9:35累计)': 0,
                   '站稳均价线': 0, '稳步推升': 0}
    total_pairs = 0
    signals = []          # 全5条件AND
    signals_4 = []        # 忽略换手率(条件1,2,4,5)
    baseline = []         # 全池每日9:35买入 T+1开盘收益

    for code, name in codes:
        bars_by_day = bars.get(code, {})
        for d in days:
            bd = bars_by_day.get(d)
            if not bd:
                continue
            by_label = first_ten_minutes(bd)
            b925 = by_label.get('09:25')
            b930 = by_label.get('09:30')
            if b930 is None:
                continue
            drec = daily_idx.get((code, d))
            if not drec:
                continue
            pre_close = drec.get('pre_close')
            if not pre_close:
                continue
            brec = basic_idx.get((code, d))
            float_share_wan = brec.get('float_share') if brec else None
            full_turnover = brec.get('turnover_rate') if brec else None
            full_volratio = brec.get('volume_ratio') if brec else None

            price935 = b930['close']
            cum_vol = (b925['volume'] if b925 else 0) + b930['volume']
            cum_amt = (b925['amount'] if b925 else 0) + b930['amount']
            if cum_vol <= 0:
                continue
            total_pairs += 1

            # 过去5交易日同期量均值(用于量比)
            prev_vols = []
            idx = days.index(d)
            for pd_ in days[max(0, idx - 5):idx]:
                pbd = bars_by_day.get(pd_)
                if pbd:
                    pl = first_ten_minutes(pbd)
                    p925 = pl.get('09:25'); p930 = pl.get('09:30')
                    if p930:
                        prev_vols.append((p925['volume'] if p925 else 0) + p930['volume'])
            vol_ratio = None
            if prev_vols:
                vol_ratio = cum_vol / (np.mean(prev_vols))

            chg = price935 / pre_close - 1
            vwap = cum_amt / cum_vol
            turnover935 = None
            if float_share_wan:
                turnover935 = cum_vol / (float_share_wan * 10000) * 100.0

            c1 = vol_ratio is not None and vol_ratio > 3
            c2 = 0.01 <= chg <= 0.05
            c3 = turnover935 is not None and 0.03 <= turnover935 <= 0.08
            c4 = price935 >= vwap
            c5 = b930['close'] >= b930['open'] and b930['close'] >= (b930['high'] + b930['low']) / 2

            if c1: cond_counts['量比>3'] += 1
            if c2: cond_counts['涨幅1-5%'] += 1
            if c3: cond_counts['换手3-8%(9:35累计)'] += 1
            if c4: cond_counts['站稳均价线'] += 1
            if c5: cond_counts['稳步推升'] += 1

            # 次日收益
            nd = next_day_map.get((code, d))
            t1_open = None; t1_close = None; same_close = drec.get('close')
            if nd:
                t1_open = nd['open'] / price935 - 1
                t1_close = nd['close'] / price935 - 1

            rec = dict(code=code, name=name, date=d, price935=price935, chg=chg,
                       vol_ratio=vol_ratio, turnover935=turnover935,
                       full_turnover=full_turnover, full_volratio=full_volratio,
                       t1_open=t1_open, t1_close=t1_close, same_close=same_close)

            # 基线: 全池每日9:35买入 T+1开盘(有次日才记)
            if t1_open is not None:
                baseline.append(t1_open)

            if c1 and c2 and c3 and c4 and c5:
                signals.append(rec)
            if c1 and c2 and c4 and c5:
                signals_4.append(rec)

    def stats(recs, key):
        vals = [r[key] for r in recs if r.get(key) is not None]
        if not vals:
            return None
        a = np.array(vals)
        return dict(n=len(a), win=(a > 0).mean() * 100, mean=a.mean() * 100,
                    median=np.median(a) * 100, std=a.std() * 100,
                    mx=a.max() * 100, mn=a.min() * 100)

    out = []
    out.append("=" * 60)
    out.append("五步法 早盘9:35选股 历史回测报告")
    out.append("=" * 60)
    out.append(f"样本: 固定池 {len(codes)} 只 | 窗口 {START} ~ {END} ({len(days)}交易日)")
    out.append(f"有效股票-日样本: {total_pairs}")
    out.append("")
    out.append("--- 逐条件命中(单条件, 全样本) ---")
    for k, v in cond_counts.items():
        out.append(f"  {k}: {v}  ({v/total_pairs*100:.1f}%)")
    out.append("")
    out.append("--- 全5条件同时满足(AND) ---")
    if signals:
        out.append(f"  信号数: {len(signals)}")
        for k in ['t1_open', 't1_close', 'same_close']:
            s = stats(signals, k)
            if s:
                out.append(f"  {k}: 胜率{s['win']:.1f}% 均值{s['mean']:+.2f}% 中位{s['median']:+.2f}% n={s['n']}")
    else:
        out.append("  信号数: 0  (换手率条件在9:35几乎不可达, 见下)")
    out.append("")
    out.append("--- 忽略换手率(条件1,2,4,5 AND) ---")
    if signals_4:
        out.append(f"  信号数: {len(signals_4)}")
        for k in ['t1_open', 't1_close', 'same_close']:
            s = stats(signals_4, k)
            if s:
                out.append(f"  {k}: 胜率{s['win']:.1f}% 均值{s['mean']:+.2f}% 中位{s['median']:+.2f}% n={s['n']}")
        # 这些信号的full-day换手率分布
        ft = [r['full_turnover'] for r in signals_4 if r.get('full_turnover') is not None]
        if ft:
            out.append(f"  这些信号全天换手率: 中位{np.median(ft):.1f}% 范围{min(ft):.1f}%~{max(ft):.1f}%")
    out.append("")
    out.append("--- 基线对照(全池每日9:35买入 T+1开盘) ---")
    s = stats([{'t1_open': x} for x in baseline], 't1_open')
    if s:
        out.append(f"  n={s['n']} 胜率{s['win']:.1f}% 均值{s['mean']:+.2f}% 中位{s['median']:+.2f}%")
    out.append("")
    out.append("注意: 以上为毛收益, 未扣佣金(万2.5双边)/印花税(卖出千1)/滑点, 净收益约再减0.2%~0.3%")
    report = "\n".join(out)
    print(report)
    with open(os.path.join(CACHE_DIR, 'report.txt'), 'w', encoding='utf-8') as f:
        f.write(report)
    # 保存信号明细
    with open(os.path.join(CACHE_DIR, 'signals.json'), 'w', encoding='utf-8') as f:
        json.dump(signals_4, f, ensure_ascii=False, default=str)
    log("DONE")


if __name__ == '__main__':
    main()
