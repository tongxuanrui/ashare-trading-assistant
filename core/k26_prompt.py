"""
K2.6 做T分析模板 v4 — 100分制+完整数据包
修复: 16→100分制、L2买卖比强制、五维全参数、同板块对比、数据新鲜度熔断
"""
import sys; sys.path.insert(0, '.')
from core.database import get_conn
import os, json, sqlite3, urllib.request
from datetime import datetime
from core.domain.main_force_tracker import get_stock_main_force_flow, get_main_force_memory
from core.domain.timing_strategies import check_timing_signals
from core.domain.sector_tracker import find_sector_for_stock, identify_cycle_phase, get_sector_stocks
from core.domain.market_state import detect_market_state
from core.database import get_current_holdings
from core.five_dimension import calculate_five_dimension_score
from core.l2_pg import fetchone


def build_k26_prompt(code: str) -> str:
    fc = code + ('.SZ' if code.startswith(('0','3')) else '.SH')
    today_str = datetime.now().strftime('%Y-%m-%d')
    
    # 先获取不需要DB的数据
    sector = find_sector_for_stock(code)
    sector_last_date = ''
    flow = get_stock_main_force_flow(code, 1)
    timing = check_timing_signals(fc)
    phase = identify_cycle_phase(sector) if sector else {}
    # 实时板块热度(替代过期sector_rotation_status)
    from core.realtime_sector import get_realtime_sector_heat
    sector_heat = get_realtime_sector_heat(sector) if sector else {}
    
    # 委托vs成交背离检测
    spoof_signal = ''
    try:
        from core.l2_query import get_l2_trans, get_l2_order
        t = get_l2_trans(code, today_str)
        o = get_l2_order(code, today_str)
        if t and o and t['count'] > 100 and o['count'] > 100:
            t_bs, o_bs = t['bs_ratio'], o['bs_ratio']
            gap = abs(o_bs - t_bs)
            if gap > 0.3:
                if o_bs > t_bs:
                    spoof_signal = f'诱多! 委托B/S={o_bs:.2f} vs 成交B/S={t_bs:.2f} 背离{gap:.2f}'
                else:
                    spoof_signal = f'诱空! 委托B/S={o_bs:.2f} vs 成交B/S={t_bs:.2f} 背离{gap:.2f}'
            elif gap > 0.15:
                spoof_signal = f'委托成交轻度背离(委托{o_bs:.2f} vs 成交{t_bs:.2f})'
    except: pass
    
    # 新闻驱动因子
    news_impact = ''
    try:
        from core.news_sector_bridge import get_sector_news_impact
        ni = get_sector_news_impact(sector, hours=24) if sector else {}
        if ni and ni.get('count', 0) > 0:
            top = ni.get('top_news', [{}])[0]
            news_impact = f'{ni["sentiment"]}({ni["count"]}条) | {top.get("title","")[:60]}'
    except: pass
    
    # 全市场情绪(从L2汇总)
    market_sentiment = '中性'
    try:
        r_ms = fetchone("""
            select sum(case when bs_flag='B' then trade_amount else 0 end) as B,
            sum(case when bs_flag='S' then trade_amount else 0 end) as S,
            count(distinct code) as stocks
            from l2_trans where trade_date=%s
        """, (today_str,))
        if r_ms and r_ms[0] and r_ms[1]:
            ms_bs = r_ms[0]/max(r_ms[1],1)
            ms_stocks = r_ms[2] or 0
            if ms_bs > 1.1: market_sentiment = f'积极偏买({ms_stocks}只有L2 B/S={ms_bs:.2f})'
            elif ms_bs < 0.9: market_sentiment = f'谨慎偏卖({ms_stocks}只有L2 B/S={ms_bs:.2f})'
            else: market_sentiment = f'中性({ms_stocks}只有L2 B/S={ms_bs:.2f})'
    except: pass
    sector_last_date = sector_heat.get('checked_at','')[:10] if sector_heat else ''
    # 板块热度用tushare实时数据,无新鲜度问题
    if sector_last_date and sector_last_date[:10] != today_str[:10]:
        data_stale.append('板块热度'+sector_last_date)
    market = detect_market_state()
    holdings = get_current_holdings()
    held = any(code in k for k in holdings.keys())
    
    with get_conn() as c:
        # 从rt_k获取实时价格
        live_price = 0
        try:
            import tushare as ts, os
            pro = ts.pro_api(os.getenv('TUSHARE_TOKEN'))
            df_rt = pro.query('rt_k', ts_code=fc)
            if len(df_rt) > 0:
                live_price = float(df_rt.iloc[0]['close'])
        except:
            pass
        
        # K线数据: 优先tushare实时API,回退cache_daily
        rows3 = rows20 = []
        try:
            df_all = pro.daily(ts_code=fc, limit=30)
            if len(df_all) > 0:
                rows = [{'trade_date': r['trade_date'], 'open': r['open'], 'high': r['high'],
                         'low': r['low'], 'close': r['close'], 'vol': r['vol']}
                        for _, r in df_all.iterrows()]
                rows20 = rows[:20]
                rows3 = rows[:3]
        except:
            pass
        
        # 回退: cache_daily
        if not rows3:
            rows3 = c.execute(
                "SELECT trade_date,open,high,low,close,vol FROM cache_daily "
                "WHERE code=? ORDER BY trade_date DESC LIMIT 3", (fc,)
            ).fetchall()
        if not rows20:
            rows20 = c.execute(
                "SELECT trade_date,open,high,low,close,vol FROM cache_daily "
                "WHERE code=? ORDER BY trade_date DESC LIMIT 10", (fc,)
            ).fetchall()
        if not rows20:
            rows20 = c.execute(
                "SELECT trade_date,open,high,low,close,vol FROM cache_daily "
                "WHERE code=? ORDER BY trade_date DESC LIMIT 25", (fc,)
            ).fetchall()
        
        # L2 B/S比
        l2_b = fetchone(
            "SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='B'",
            (code, today_str)
        )[0] or 0
        l2_s = fetchone(
            "SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='S'",
            (code, today_str)
        )[0] or 0
        l2_count = l2_b + l2_s
        l2_bs_ratio = round(l2_b / max(1, l2_s), 2)
    
    # K线处理
    kline20 = [dict(r) for r in reversed(rows20)]
    kline20 = [dict(r) for r in reversed(rows20)]
    latest = kline20[-1] if kline20 else {'close':0,'high':0,'low':0,'open':0}
    price = live_price if live_price > 0 else latest['close']  # 优先rt_k实时价
    yesterday = kline20[-2] if len(kline20) >= 2 else latest
    
    # ATR(14)
    if len(kline20) >= 14:
        tr_list = []
        for i in range(1, len(kline20)):
            h = kline20[i]['high']; l = kline20[i]['low']; pc = kline20[i-1]['close']
            tr_list.append(max(h-l, abs(h-pc), abs(l-pc)))
        atr = sum(tr_list[-14:]) / 14
    else:
        atr = (latest['high'] - latest['low']) if latest else 0
    
    amplitudes = [(k['high']-k['low'])/k['low']*100 if k['low'] else 0 for k in kline20[-5:]]
    avg_amplitude = sum(amplitudes)/len(amplitudes) if amplitudes else 0
    
    # 量比
    if len(kline20) >= 6:
        vol_today = kline20[-1]['vol'] if kline20 else 0
        vol_avg5 = sum(k['vol'] for k in kline20[-6:-1]) / 5
        vol_ratio = vol_today / max(1, vol_avg5)
    else:
        vol_ratio = 1.0
    
    # RSI(14)
    closes = [k['close'] for k in kline20]
    if len(closes) >= 15:
        gains=[]; losses=[]
        for i in range(1,len(closes)):
            d=closes[i]-closes[i-1]; gains.append(max(d,0)); losses.append(max(-d,0))
        avg_gain=sum(gains[-14:])/14; avg_loss=sum(losses[-14:])/14
        rsi14=100-100/(1+avg_gain/max(0.01,avg_loss))
    else:
        rsi14=None
    
    # MACD
    if len(closes) >= 35:
        ema12=closes[0]; ema26=closes[0]; dif_list=[]
        for v in closes[1:]:
            ema12=v*2/13+ema12*11/13
            ema26=v*2/27+ema26*25/27
            dif_list.append(ema12-ema26)
        dif=dif_list[-1]
        dea_val=sum(dif_list[-9:])/9 if len(dif_list)>=9 else dif
        macd_bar=(dif-dea_val)*2
        if dif>dea_val and macd_bar>0: macd_signal='golden_cross'
        elif dif<dea_val and macd_bar<0: macd_signal='death_cross'
        elif dif>0 and dif>dea_val: macd_signal='golden_cross'
        elif dif<0 and dif<dea_val: macd_signal='death_cross'
        else: macd_signal='neutral'
    else:
        macd_signal='neutral'
    
    # 均线
    if len(closes) >= 20:
        ma20=sum(closes[-20:])/20
        ma5=sum(closes[-5:])/5 if len(closes)>=5 else ma20
        ma10=sum(closes[-10:])/10 if len(closes)>=10 else ma20
        ma60=sum(closes[-60:])/60 if len(closes)>=60 else 0
    else:
        ma20=ma5=price; ma10=price; ma60=0
    
    flow_today = flow.get('total_net', 0) or 0
    est_turnover = 4 if vol_ratio > 1.5 else (3 if vol_ratio > 1 else 2)
    five = calculate_five_dimension_score(
        price=price, ma5=ma5, ma10=ma10, ma20=ma20, ma60=ma60,
        net_mf=flow_today, net_mf_5d=flow.get('total_net_5d', 0) or 0,
        turnover=est_turnover, sector_change=(phase.get('change_pct', 0) or 0),
        market_avg_change=0, up_count=0, down_count=0,
        rsi=rsi14, macd_signal=macd_signal, vol_ratio=vol_ratio,
    )
    
    # 同板块
    sector_stocks_text = ''
    if sector:
        try:
            stocks = get_sector_stocks(sector, limit=8)
            if stocks:
                sector_stocks_text = '\n## 同板块个股今日走势\n'
                for s in stocks[:8]:
                    sc = s.get('code','?'); sn = s.get('name','')
                    cp_s = s.get('price',0); chg_s = s.get('change_pct',0)
                    l2s_cnt = s.get('l2_count',0)
                    marker = ' ←本股' if sc.replace('.SZ','').replace('.SH','') == code else ''
                    sector_stocks_text += f"  {sn}({sc}) {cp_s:.2f} {chg_s:+.1f}% L2={l2s_cnt}{marker}\n"
        except: pass
    
    # 全市场情绪信号
    sig_summary = ''
    sig_max_ts = ''
    try:
        sig_d = json.loads(urllib.request.urlopen(
            f'https://realtime-news.top/api/factor/signals_summary?api_key={os.getenv("REALTIME_NEWS_API_KEY")}',
            timeout=8).read())
        market_signals = sig_d.get('signals', [])
        pool = {'000762','002085','002261','002896','002906','300170','600010','600118','600206',
                '601899','603019','002015','300442','002837','000815','002487','300803','600111',
                '300339','002709','600487','000938','002074','600595','002272'}
        pool_sig = [s for s in market_signals if s.get('stock_code','') in pool]
        sig_max_ts = max((s.get('ts_bucket','') for s in pool_sig), default='')
        if pool_sig:
            lines = []
            for s in pool_sig:
                d = 'UP' if s.get('direction',0) > 0 else 'DOWN'
                lines.append(f"  {s.get('name','')}({s.get('stock_code','')}) {d} score={s.get('score',0):.2f} conf={s.get('confidence',0)}%")
            signal_age = f' [as_of:{str(sig_max_ts)[:16]}]' if sig_max_ts else ''
            sig_summary = '\n## Signal Summary ({n} stocks{age})\n'.format(n=len(pool_sig), age=signal_age) + '\n'.join(lines)
    except:
        pass
    
    # 情绪因子
    try:
        from core.sentiment_factor import get_factor
        sent = get_factor(code, realtime=True) or {}
    except:
        sent = {}
    # 做T因子(VWAP+L2同步率+振幅)
    it_data = {}
    try:
        from core.intraday_factors import pack_intraday_data
        it_data = pack_intraday_data(code, price)
    except:
        pass
    
    # 心法规则检查
    heuristic_note = ''
    try:
        from core.heuristic_engine import check as heuristic_check, summarize
        h_ctx = {
            'sector_down_count': sector_heat.get('down', 0),
            'stock_chg': ((price / yesterday['close'] - 1) * 100) if yesterday.get('close') else 0,
            'sector_phase': sector_heat.get('phase', '?'),
            'sector_score': sector_heat.get('heat', 0),
            'sector_name': sector or '?',
            'sh_index_pct': 0,
            'pool_down_ratio': 0,
            'five_dim': five.get('total', 0),
            'data_integrity': integrity_pct,
            'l2_bs_ratio': l2_bs_ratio,
            'vol_ratio': vol_ratio,
            'hour': datetime.now().hour,
            'minute': datetime.now().minute,
            'consecutive_losses': 0,
            'price_up': False,
            'big_order_net': 0,
            'prev_day_chg': 0,
            'position_pct': 0,
        }
        h_hits = heuristic_check(h_ctx)
        if h_hits:
            heuristic_note = summarize(h_hits)
    except:
        pass
    
    mem = get_main_force_memory(code)
    mem_score = mem.get('memory_score', 0)
    
    # 择时共识
    tb = sum(1 for v in timing.values() if isinstance(v,dict) and v.get('signal')=='buy')
    ts = sum(1 for v in timing.values() if isinstance(v,dict) and v.get('signal')=='sell')
    if tb>ts: timing_consensus = f"偏多({tb}B/{ts}S)"
    elif ts>tb: timing_consensus = f"偏空({tb}B/{ts}S)"
    else: timing_consensus = f"中性({tb}B/{ts}S)"
    
    signal_lines = []
    for k, v in timing.items():
        if isinstance(v, dict) and v.get('note') and k != 'turtle':
            signal_lines.append(f"  - {k}: {v['signal']} — {v['note']}")
    
    k3_text = '\n'.join(
        f"  {r['trade_date']} O{r['open']:.2f} H{r['high']:.2f} L{r['low']:.2f} C{r['close']:.2f} V{r['vol']:.0f}"
        for r in reversed(rows3)
    )
    # 20日紧凑格式: 3列数字, K2.6自行计算所有指标
    _r20 = kline20  # 最近在前
    closes_20 = ','.join(f"{r['close']:.2f}" for r in _r20)
    highs_20 = ','.join(f"{r['high']:.2f}" for r in _r20)
    lows_20 = ','.join(f"{r['low']:.2f}" for r in _r20)
    k20_text = f"closes: [{closes_20}]\\nhighs:  [{highs_20}]\\nlows:   [{lows_20}]"
    
    l2_bias = '偏买' if l2_bs_ratio>1.05 else ('偏卖' if l2_bs_ratio<0.95 else '中性')
    if l2_bs_ratio<0.90: l2_bias = '严重偏卖出货'
    
    # ═══ 数据完整性+新鲜度检查 ═══
    data_gaps = []
    data_stale = []
    if l2_count == 0: data_gaps.append('今日L2缺失')
    if not kline20 or len(kline20) < 5: data_gaps.append('K线不足5日')
    if rsi14 is None: data_gaps.append('RSI计算失败')
    if not sector: data_gaps.append('板块缺失')
    # 新鲜度
    if kline20:
        lkd = str(kline20[-1].get('trade_date',''))
        if lkd and lkd != today_str:
            from core.trading_calendar import is_trade_day
            from datetime import date as dt_date
            if is_trade_day(dt_date.today()):
                data_stale.append('K线'+lkd+'<>'+today_str)
    if sent:
        sts = sent.get('as_of','') or sent.get('ts_bucket','')
        if sts and str(sts)[:10] != today_str[:10]: data_stale.append('情绪'+str(sts)[:10])
    if price <= 0: data_gaps.append('价格无效')
    if sig_max_ts and str(sig_max_ts)[:10] != today_str[:10]: data_stale.append('信号'+str(sig_max_ts)[:10])
    price_source = 'rt_k实时' if live_price > 0 else 'cache_daily收盘'
    
    integrity_pct = max(0, 100 - len(data_gaps)*20 - len(data_stale)*10)
    circuit_note = ''
    if integrity_pct < 70:
        circuit_note = '\n## ⛔ 熔断：完整性{}% 缺失{} 滞后{}。禁止给操作建议，只呈现数据。\n'.format(integrity_pct, data_gaps, data_stale)
    elif integrity_pct < 85:
        circuit_note = '\n## ⚠ 警告：完整性{}% 缺失{} 滞后{}。谨慎判断。\n'.format(integrity_pct, data_gaps, data_stale)
    elif data_stale:
        circuit_note = '\n## 📌 新鲜度提示：{}。注意时效性。\n'.format(data_stale)
    
    rsi_display = '{:.1f}'.format(rsi14) if rsi14 else '?'
    
    prompt = """---
stock: "{code}"
price: {price} [{price_source}]
ma5: {ma5:.2f} ma10: {ma10:.2f} ma20: {ma20:.2f}
atr14: {atr:.2f}  vol_ratio: {vol_ratio:.1f}  rsi14: {rsi_display}
avg_amplitude_5d: {avg_amplitude:.1f}%
flow_today_w: {flow_today:.0f}
five_dim: {five_total}/100 (技术{five_tech}/30 资金{five_fund}/25 板块{five_sector}/20)
mem_score: {mem_score}
timing_consensus: "{timing_consensus}"
macd: "{macd_signal}"
l2_today: {l2_count} (B={l2_b} S={l2_s} B/S比={l2_bs_ratio:.2f} {l2_bias})
sector: "{sector_name}"  phase: "{phase_label}"
market: "{market_label}"
held: {held_str}  holdings: {holdings_count}
---

【A股做T决策分析】{code}
{circuit_note}{heuristic_note}

## 关键价位与波动
- 现价: {price:.2f} | MA5={ma5:.2f} MA10={ma10:.2f} MA20={ma20:.2f}
- 昨收: {yesterday_close:.2f} | 开盘: {latest_open:.2f}
- 昨日高: {yesterday_high:.2f} | 昨日低: {yesterday_low:.2f}
- 前5日均振幅: {avg_amplitude:.1f}% | 量比: {vol_ratio:.1f}
- ATR(14): {atr:.2f}

## 近3日K线(OHLCV)
{k3_text}

## 资金与L2
- 今日主力净流: {flow_today:.0f}万
- L2逐笔: {l2_count}笔 (买{l2_b}/卖{l2_s}) B/S比={l2_bs_ratio:.2f} -> {l2_bias}
- MACD: {dif:.3f} | RSI(14): {rsi14:.1f}
- VWAP: {it_vwap} 偏离{it_vwap_pct}%({it_vwap_bias}) | L2大单{it_syn_rate} B{it_syn_b}/S{it_syn_s} | 振幅{it_amp}% | 做T方向:{it_dir}

## 择时信号
{signal_lines_text}

## 板块与市场
- 板块: {sector_name} | {phase_label}
- 市场: {market_label}
- 全市场情绪: {market_sentiment}
- 新闻驱动: {news_impact}
- 委托背离: {spoof_signal}
{sector_stocks_text}{sig_summary}
## 自有系统评分(100分制)
- 五维: {five_total}/100 (技术{five_tech}/30 资金{five_fund}/25 板块{five_sector}/20 大盘{five_market}/15 情绪{five_sent}/10)
- 主力记忆: {mem_score}/100 | 择时共识: {timing_consensus}
- 建议: {five_suggestion}
- 情绪: sent_1d={sent_1d:.2f} sent_30m={sent_30m:.2f} flow={sent_flow:.2f} sector_res={sent_sector:.2f} macro={sent_macro:.2f}

## 持仓状态
- 已持有: {held_display} | 总持仓{holdings_count}只

## 20日K线(compact, K2.6自行计算MA/RSI/ATR)
{k20_text}
---
请分析:
1. 做T可行性(振幅是否够?流动性是否足?)
2. 方向(先买后卖/先卖后买/观望)
3. 关键入场/离场价位
4. 仓位建议%
5. 止损位
6. 风险提示
7. [归因] driving_factors(推动本结论的主因子,格式:因子=值=>贡献方向) rejected_factors(被排除的负面因子,格式:因子=值=>为何不采纳)

=== 必须执行的分析步骤(缺一不可) ===
A. [板块对比] 列出同板块同类股票的涨幅排名,判断该股是否板块龙头
B. [MA20判断] 明确回答"是否站上MA20" 列出计算的MA5/MA10/MA20值
C. [L2验证] 引用L2 B/S数据,说明主力在买还是卖
D. [逆涨排查] 如果板块涨,该股是否跟涨? 如果板块跌,该股是否抗跌?
E. [绝对化禁令] 禁止使用"不会涨了/已成明牌/确定切换"等绝对化词汇
F. [技术指标] 引用上方MA5/MA10/MA20/RSI/MACD/ATR数据""".format(
        code=code, price=price, price_source=price_source, ma5=ma5, ma10=ma10, ma20=ma20,
        atr=atr, vol_ratio=vol_ratio, rsi_display=rsi_display, dif=dif, rsi14=rsi14,
        avg_amplitude=avg_amplitude, flow_today=flow_today,
        five_total=five['total'], five_tech=five['technical'],
        five_fund=five['fund'], five_sector=five['sector'],
        five_market=five['market'], five_sent=five['sentiment'],
        five_suggestion=five.get('suggestion',''),
        mem_score=mem_score, timing_consensus=timing_consensus,
        macd_signal=macd_signal, l2_count=l2_count, l2_b=l2_b, l2_s=l2_s,
        l2_bs_ratio=l2_bs_ratio, l2_bias=l2_bias,
        sector_name=sector or '?', phase_label=sector_heat.get('phase','?'), sector_heat_val=sector_heat.get('heat',0),
        market_label=market['label'], market_sentiment=market_sentiment, news_impact=news_impact, spoof_signal=spoof_signal,
        held_str='true' if held else 'false', holdings_count=len(holdings),
        circuit_note=circuit_note, heuristic_note=heuristic_note,
        yesterday_close=yesterday['close'], latest_open=latest['open'],
        yesterday_high=yesterday['high'], yesterday_low=yesterday['low'],
        k3_text=k3_text, signal_lines_text=chr(10).join(signal_lines) if signal_lines else '  无特殊信号',
        sector_stocks_text=sector_stocks_text, sig_summary=sig_summary,
        k20_text=k20_text,
        sent_1d=sent.get('news_sent_1d',0), sent_30m=sent.get('news_sent_30m',0),
        sent_flow=sent.get('main_flow_ratio',0), sent_sector=sent.get('sector_resonance_30m',0),
        sent_macro=sent.get('macro_risk_gate',0),
        held_display='是' if held else '否',
        it_vwap=it_data.get('vwap',0), it_vwap_pct=it_data.get('vwap_pct',0),
        it_vwap_bias=it_data.get('vwap_bias','?'), it_syn_rate=it_data.get('syn_rate',0),
        it_syn_b=it_data.get('syn_b',0), it_syn_s=it_data.get('syn_s',0),
        it_syn_label=it_data.get('syn_label','?'), it_amp=it_data.get('amp_5d',0),
        it_dir=it_data.get('direction','?'),
    )
    
    return prompt


if __name__ == '__main__':
    print(build_k26_prompt('600595'))
