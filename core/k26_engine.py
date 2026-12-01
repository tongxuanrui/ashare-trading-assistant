"""
K2.6 多轮分析引擎 v4
三轮投递: 技术面 → 资金面 → 综合决策
每轮聚焦一个维度，数据不溢出
"""
import sys; sys.path.insert(0, '.')
from core.database import get_conn
from datetime import datetime
from core.domain.main_force_tracker import get_stock_main_force_flow, get_main_force_memory
from core.domain.timing_strategies import check_timing_signals
from core.domain.sector_tracker import find_sector_for_stock, find_stocks_in_same_sector, identify_cycle_phase
from core.domain.market_state import detect_market_state
from core.database import get_current_holdings
from core.five_dimension import calculate_five_dimension_score


class K26Analyzer:
    """K2.6 多轮分析协调器"""
    
    def __init__(self, code: str):
        self.code = code
        self.fc = code + ('.SZ' if code.startswith(('0','3')) else '.SH')
        self._load_data()
    
    def _load_data(self):
        """一次性加载全部数据，三轮共享"""
        with get_conn() as c:
            # K线
            self.k3 = [dict(r) for r in reversed(c.execute(
                "SELECT * FROM cache_daily WHERE code=? ORDER BY trade_date DESC LIMIT 3", (self.fc,)
            ).fetchall())]
            self.k10 = [dict(r) for r in reversed(c.execute(
                "SELECT * FROM cache_daily WHERE code=? ORDER BY trade_date DESC LIMIT 10", (self.fc,)
            ).fetchall())]
            from core.l2_pg import fetchone
            self.l2 = fetchone(
                "SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s",
                (self.code, datetime.now().strftime('%Y-%m-%d'))
            )[0]
            
            # L2大单方向
            l2_flow = fetchone("""
                SELECT SUM(buy_turnover_0+buy_turnover_1) as big_buy,
                       SUM(sell_turnover_0+sell_turnover_1) as big_sell
                FROM l2_flow WHERE code=%s AND trade_date=(SELECT MAX(trade_date) FROM l2_flow WHERE code=%s)
            """, (self.code, self.code))
            self.big_buy = (l2_flow[0] or 0) / 1000000 if l2_flow else 0
            self.big_sell = (l2_flow[1] or 0) / 1000000 if l2_flow else 0
        
        # 主力
        # 主力 —— 降级：今天没数据用最近有数据的
        self.flow = get_stock_main_force_flow(self.code, 1)
        if self.flow.get('total_net', 0) == 0:
            for days in [3, 5, 10]:
                self.flow = get_stock_main_force_flow(self.code, days)
                if self.flow.get('total_net', 0) != 0:
                    break
        self.mem = get_main_force_memory(self.code)
        
        # 技术指标
        latest = self.k10[-1] if self.k10 else {'close':0,'high':0,'low':0,'open':0}
        self.price = latest['close']
        
        # ATR
        if len(self.k10) >= 14:
            trs = []
            for i in range(1, len(self.k10)):
                tr = max(self.k10[i]['high']-self.k10[i]['low'],
                         abs(self.k10[i]['high']-self.k10[i-1]['close']),
                         abs(self.k10[i]['low']-self.k10[i-1]['close']))
                trs.append(tr)
            self.atr = sum(trs[-14:])/14
        else:
            self.atr = 0.29
        
        # 5日振幅
        amps = []
        for k in self.k10[-5:]:
            amps.append((k['high']-k['low'])/k['low']*100 if k['low'] else 0)
        self.avg_amp = sum(amps)/len(amps) if amps else 0
        
        # 五维评分
        closes20 = [k['close'] for k in self.k10[-20:]] if len(self.k10)>=20 else [self.price]
        ma20 = sum(closes20)/len(closes20)
        ma5 = sum(closes20[-5:])/5 if len(closes20)>=5 else ma20
        # vol_ratio和turnover从rt_k获取
        real_vol_ratio = 1.0
        real_turnover = 2
        real_sector_chg = 0
        try:
            import tushare as ts, os
            pro = ts.pro_api(os.getenv('TUSHARE_TOKEN'))
            rt = pro.rt_k(ts_code=self.fc)
            if len(rt) > 0:
                self.price = float(rt.iloc[0]['close'])
                vol = float(rt.iloc[0]['vol'])
                amount = float(rt.iloc[0]['amount'])
                # vol_ratio: 今日量/5日均量 (不是换手率!)
                if self.k10 and len(self.k10) >= 6:
                    avg5_vol = sum(k.get('vol',0) for k in self.k10[-6:-1]) / 5
                    real_vol_ratio = vol / avg5_vol if avg5_vol > 0 else 1.0
                # turnover估算: 成交额/流通市值*100
                if amount > 0:
                    real_turnover = round(amount / 1e8, 2)  # 粗略估算
        except: pass
        try:
            from core.domain.sector_tracker import find_sector_for_stock, get_realtime_sector_heat
            s = find_sector_for_stock(self.code)
            if s:
                heat = get_realtime_sector_heat(s) if callable(get_realtime_sector_heat) else {}
                real_sector_chg = heat.get('pct_chg', heat.get('change', 0))
        except: pass
        self.five = calculate_five_dimension_score(
            price=self.price, ma5=ma5, ma10=ma5, ma20=ma20, ma60=0,
            net_mf=self.flow.get('total_net',0) or 0,
            net_mf_5d=self.flow.get('total_net_5d',0) or 0,
            turnover=real_turnover, sector_change=real_sector_chg,
            market_avg_change=0, up_count=0, down_count=0,
            rsi=None, macd_signal='neutral', vol_ratio=real_vol_ratio,
        )
        
        # 择时
        self.timing = check_timing_signals(self.fc)
        self.timing_sell = sum(1 for v in self.timing.values() if isinstance(v,dict) and v.get('signal')=='sell')
        self.timing_buy = sum(1 for v in self.timing.values() if isinstance(v,dict) and v.get('signal')=='buy')
        
        # 板块
        self.sector = find_sector_for_stock(self.code)
        self.phase = identify_cycle_phase(self.sector) if self.sector else {}
        self.same_sector = find_stocks_in_same_sector(self.code) if self.sector else []
        
        # 市场
        self.market = detect_market_state()
        
        # 涨跌幅(K2.6要求)
        if len(self.k10) >= 2:
            self.change_1d = round((self.k10[-1]['close'] - self.k10[-2]['close']) / self.k10[-2]['close'] * 100, 2)
        else:
            self.change_1d = 0
        if len(self.k10) >= 6:
            self.change_5d = round((self.k10[-1]['close'] - self.k10[-6]['close']) / self.k10[-6]['close'] * 100, 2)
        else:
            self.change_5d = 0
        # 涨停跌停
        self.limit_up = round(self.price * 1.1, 2) if self.price else 0
        self.limit_down = round(self.price * 0.9, 2) if self.price else 0
        # MA5/MA20
        self.ma5 = round(ma5, 2)
        self.ma20 = round(ma20, 2)
        
        # 持仓
        self.holdings = get_current_holdings()
        self.held = any(self.code in k for k in self.holdings.keys())
        
        # 同板块对比
        self.sector_peers = []
        for s in self.same_sector[:5]:
            self.sector_peers.append(f"{s.get('stock_name','?')} role={s.get('stock_role','?')}")
    
    def round1_technical(self) -> str:
        """第一轮: 技术面"""
        k3_text = '\n'.join(
            f"  {k['trade_date']} O{k['open']:.2f} H{k['high']:.2f} L{k['low']:.2f} C{k['close']:.2f} V{k['vol']:.0f}"
            for k in self.k3
        )
        yesterday = self.k10[-2] if len(self.k10)>=2 else (self.k10[-1] if self.k10 else {"close":0,"open":0,"high":0,"low":0})
        signals = '\n'.join(
            f"  - {k}: {v['signal']} — {v['note']}" 
            for k,v in self.timing.items() if isinstance(v,dict) and v.get('note') and k!='turtle'
        )
        
        return f"""【Round1 技术面】{self.code}

## 关键价位
现价{self.price} | 昨收{yesterday['close']:.2f} | 开盘{self.k3[-1]['open']:.2f}
昨高{yesterday['high']:.2f} | 昨低{yesterday['low']:.2f}
ATR(14):{self.atr:.2f} | 5日均振幅:{self.avg_amp:.1f}%

## 3日K线
{k3_text}

## 择时信号
{signals}
择时共识: {self.timing_buy}B/{self.timing_sell}S

## 五维评分: {self.five['total']}/100 (技术{self.five['technical']}/资金{self.five['fund']})

请分析:1)技术面趋势 2)关键支撑/压力 3)做T可行性(振幅够不够)"""

    def round2_capital(self) -> str:
        """第二轮: 资金面"""
        flow_text = ' | '.join(
            f"{d['date'][-5:]}:{d['net_wan']:.0f}万{d['direction']}"
            for d in self.flow.get('daily_flows',[])
        )
        
        holdings_detail = []
        for k,v in self.holdings.items():
            name = v.get('name',k)
            cost = v.get('cost_price',0)
            shares = v.get('total_after',0)
            holdings_detail.append(f"{name}: {shares}股@{cost}")
        
        return f"""【Round2 资金面】{self.code}

## 主力流向
今日: {self.flow.get('total_net',0):.0f}万 | 记忆: {self.mem.get('memory_score',0)}/100
L2大单: 买{self.big_buy:.0f}万 vs 卖{self.big_sell:.0f}万 ({'偏多' if self.big_buy>self.big_sell else '偏空'})

## 持仓风险
当前持仓({len(self.holdings)}只):
{chr(10).join(f'  - {h}' for h in holdings_detail)}
{'⚠️ 已持有此股' if self.held else '未持仓'}

## 板块对比({self.sector})
{chr(10).join(f'  - {p}' for p in self.sector_peers)}

## L2活跃度: {self.l2}条逐笔

请分析:1)主力态度 2)持仓风险 3)板块中的相对强度"""
    
    def full_prompt(self, live_price: float = None) -> str:
        """融合全部数据的一站式提示词 — K2.6一次拿到全部"""
        display_price = live_price if live_price else self.price
        k3_text = '\n'.join(
            f"  {k['trade_date']} O{k['open']:.2f} H{k['high']:.2f} L{k['low']:.2f} C{k['close']:.2f} V{k['vol']:.0f}"
            for k in self.k3
        )
        yesterday = self.k10[-2] if len(self.k10)>=2 else (self.k10[-1] if self.k10 else {"close":0,"open":0,"high":0,"low":0})
        signals = '\n'.join(
            f"  - {k}: {v['signal']} — {v['note']}" 
            for k,v in self.timing.items() if isinstance(v,dict) and v.get('note') and k!='turtle'
        )
        
        holdings_detail = []
        for k,v in self.holdings.items():
            name = v.get('name',k)
            cost = v.get('cost_price',0)
            shares = v.get('total_after',0)
            holdings_detail.append(f"{name}: {shares}股@{cost}")
        
        return f"""---
stock: "{self.code}"
price: {display_price}
atr14: {self.atr:.2f}
amp5d: {self.avg_amp:.1f}%
five_dim: {self.five['total']}/100 (tech{self.five['technical']}/fund{self.five['fund']})
five_detail: "{self.five.get('suggestion','')}"
l2_big_dir: "{'偏多' if self.big_buy>self.big_sell else '偏空'}"
flow_today_w: {self.flow.get('total_net',0):.0f}
mem_score: {self.mem.get('memory_score',0)}
timing: "{self.timing_buy}B/{self.timing_sell}S"
sector: "{self.sector or '?'} {self.phase.get('label','?')}"
market: "{self.market['label']}"
held: {'true' if self.held else 'false'}
holdings_count: {len(self.holdings)}
---

【A股做T分析】{self.code}

> 童心策略: 数据驱动(给数字)、风险第一(必带止损)、板块优先(先板块后个股)、MA20核心、超短风格(1-3天)、实事求是
> 
> 【系统预判 - 必须在此框架内分析】
> 五维评分{self.five['total']}/100（技术{self.five['technical']}+资金{self.five['fund']}）: {self.five.get('suggestion','')}
> 择时{self.timing_buy}B/{self.timing_sell}S: 择时偏空时不得推荐买入，择时偏多时优先推荐
> 主力记忆{self.mem.get('memory_score',0)}分: 高分优先，低分谨慎

## 价格技术
现价{self.price} | 昨收{yesterday['close']:.2f} 昨高{yesterday['high']:.2f} 昨低{yesterday['low']:.2f}
涨跌: {self.change_1d:+.2f}%(1日) {self.change_5d:+.2f}%(5日) | 涨停{self.limit_up} 跌停{self.limit_down}
MA5:{self.ma5} MA20:{self.ma20} | ATR(14):{self.atr:.2f} | 5日均振幅:{self.avg_amp:.1f}%

3日K:
{k3_text}

择时:
{signals}
共识: {self.timing_buy}B/{self.timing_sell}S

## 资金流向
主力今日: {self.flow.get('total_net',0):.0f}万 | 记忆{self.mem.get('memory_score',0)}分
L2大单: 买{self.big_buy:.0f}万 vs 卖{self.big_sell:.0f}万({'偏多' if self.big_buy>self.big_sell else '偏空'})
L2活跃: {self.l2}条
L2委托vs成交: {self._spoof_signal_str()}
{self._fundamental_str()}
{self._market_ecology_str()}
{self._minute_summary_str()}
# L2 每日画像
{self._l2_profile_str()}
# 情绪面 & 宏观
{self._sentiment_macro_str()}
{self._news_context_str()}
{self._scenario_context()}
{self._user_profile_context()}
## 板块与评分
{self.sector or '?'} {self.phase.get('label','?')} | 市场{self.market['label']}
板块同类: {', '.join(p.split(' role=')[0] for p in self.sector_peers[:3])}
五维: {self.five['total']}/100 (技术{self.five['technical']}+资金{self.five['fund']})

## 持仓
{chr(10).join(f'- {h}' for h in holdings_detail)}
{'已持此股' if self.held else '未持此股'} | 总{len(self.holdings)}只

---
请综合分析，给出:
1. 操作建议(建仓/做T/观望, 明确方向)
2. 入场/离场价位(具体数字)
3. 建议仓位%
4. 止损价位
5. 关键风险(2-3条)"""

    def round3_decision(self, r1_result: str = '', r2_result: str = '') -> str:
        """第三轮: 综合决策"""
        market_state = self.market['label']
        
        return f"""【Round3 决策】{self.code}

## 前两轮结论
[Round1技术]: {r1_result[:200] if r1_result else '待补充'}
[Round2资金]: {r2_result[:200] if r2_result else '待补充'}

## 最终上下文
市场: {market_state}
板块: {self.sector} | {self.phase.get('label','?')}
持仓: {len(self.holdings)}只 | {'已持有' if self.held else '未持有'}

## 历史约束(童心红线)
- 风险第一，必须给止损
- 给具体数字，不给模糊建议
- 超短风格，今买明卖

请综合前三轮全部信息，给出:
1. 最终操作建议(操作/不操作)
2. 具体价位+仓位+止损
3. 决策逻辑链"""

    def _fundamental_str(self) -> str:
        """从tushare获取PE/PB/市值，绝不猜测"""
        try:
            import tushare as ts, os
            token = os.getenv('TUSHARE_TOKEN')
            if not token: return ''
            ts.set_token(token)
            pro = ts.pro_api()
            code = self.code
            suffix = '.SH' if code.startswith('6') else '.SZ'
            df = pro.daily_basic(ts_code=code+suffix,
                fields='ts_code,trade_date,pe,pb,pe_ttm,total_mv,circ_mv',
                limit=1)
            if df is not None and len(df) > 0:
                row = df.iloc[0]
                parts = []
                if row['pe_ttm'] and row['pe_ttm'] > 0:
                    parts.append('PE(TTM)=%.1f' % row['pe_ttm'])
                if row['pb'] and row['pb'] > 0:
                    parts.append('PB=%.2f' % row['pb'])
                if row['total_mv'] and row['total_mv'] > 0:
                    parts.append('市值=%.0f亿' % (row['total_mv']/1e4))
                # 3. 股东户数（筹码集中度）
            try:
                hdf = pro.stk_holdernumber(ts_code=code+suffix, limit=2)
                if hdf is not None and len(hdf) >= 2:
                    latest = hdf.iloc[0]['holder_num']
                    prev = hdf.iloc[1]['holder_num']
                    if latest and prev and prev > 0:
                        change = (latest - prev) / prev * 100
                        direction = '分散' if change > 0 else '集中'
                        parts.append('股东户数' + direction + '(%.1f%%)' % abs(change))
            except Exception:
                pass
            
            # 4. 融资余额
            try:
                mdf = pro.margin_detail(ts_code=code+suffix, limit=1)
                if mdf is not None and len(mdf) > 0:
                    rzye = mdf.iloc[0].get('rzye', 0)  # 融资余额
                    if rzye and rzye > 0:
                        parts.append('融资余额=%.1f亿' % (rzye/1e8))
            except Exception:
                pass
            
            if parts:
                    return '基本面: ' + ' | '.join(parts)
        except Exception:
            pass
        return ''

    def _market_ecology_str(self) -> str:
        """涨跌停生态：涨停/跌停/炸板"""
        try:
            import tushare as ts, os
            token = os.getenv('TUSHARE_TOKEN')
            if not token: return ''
            ts.set_token(token)
            pro = ts.pro_api()
            df = pro.limit_list_d(trade_date=datetime.now().strftime('%Y%m%d'), limit=500)
            if df is not None and len(df) > 0:
                up = len(df[df['limit'] == 'U'])
                down = len(df[df['limit'] == 'D'])
                # check for炸板 (Z status)
                broken = len(df[df['limit'] == 'Z']) if 'Z' in df['limit'].values else 0
                return '涨跌停生态: 涨停%d | 跌停%d | 炸板%d' % (up, down, broken)
        except Exception:
            pass
        return ''

    def _minute_summary_str(self) -> str:
        """分时K线摘要: 今日1分钟K线关键点"""
        try:
            import tushare as ts, os
            token = os.getenv('TUSHARE_TOKEN')
            if not token: return ''
            ts.set_token(token)
            pro = ts.pro_api()
            suffix = '.SH' if self.code.startswith('6') else '.SZ'
            today = datetime.now().strftime('%Y%m%d')
            df = pro.stk_mins(ts_code=self.code+suffix, freq='1min', trade_date=today, limit=240)
            if df is not None and len(df) > 0:
                opens = df['open'].iloc[0] if 'open' in df.columns else df['close'].iloc[0]
                high = df['high'].max() if 'high' in df.columns else df['close'].max()
                low = df['low'].min() if 'low' in df.columns else df['close'].min()
                close = df['close'].iloc[-1]
                vol_sum = df['vol'].sum() if 'vol' in df.columns else 0
                latest_vol = df['vol'].iloc[-5:].sum() if len(df) >= 5 else 0
                return '今日分时: O%.2f H%.2f L%.2f C%.2f | 量%.0f手 尾盘量%.0f手' % (opens, high, low, close, vol_sum/100, latest_vol/100)
        except Exception:
            pass
        return ''

    def _orderbook_summary_str(self) -> str:
        """盘口摘要: 今日L2订单买卖比"""
        try:
            today = datetime.now().strftime('%Y-%m-%d')
            from core.l2_pg import fetchone
            row = fetchone("""SELECT
                    COUNT(*) as total,
                    SUM(CASE WHEN bs_flag='B' THEN 1 ELSE 0 END) as buys,
                    SUM(CASE WHEN bs_flag='S' THEN 1 ELSE 0 END) as sells,
                    SUM(CASE WHEN bs_flag='B' THEN order_volume*order_price ELSE 0 END)/10000 as buy_w,
                    SUM(CASE WHEN bs_flag='S' THEN order_volume*order_price ELSE 0 END)/10000 as sell_w
                FROM l2_order WHERE code=%s AND trade_date=%s""", (self.code, today))
            if row and row[0] > 0:
                net = (row[3] or 0) - (row[4] or 0)
                return '今日盘口: %d笔 B%d:S%d 买%.0fw卖%.0fw 净%+.0fw' % (row[0], row[1] or 0, row[2] or 0, row[3] or 0, row[4] or 0, net)
        except Exception:
            pass
        return ''

    def _orderbook_pressure_str(self) -> str:
        """L2盘口压力（审计报告改造: 微观结构）"""
        try:
            from core.system_upgrade import compute_orderbook_pressure
            p = compute_orderbook_pressure(self.code)
            if p:
                mapping = {'strong_buy':'强势买入','mild_buy':'温和偏多','neutral':'中性','mild_sell':'温和偏空','strong_sell':'强势卖出'}
                label = mapping.get(p.get('pressure',''), '中性')
                return '盘口压力(%s): 比%.2f 大单净%+.0fw(占比%.0f%%) 吃单价差%.3f 评分%d' % (
                    label, p['ratio'], p['big_net_w'], p['big_pct'], p['price_spread'], p['score'])
        except Exception:
            pass
        return ''

    def _l2_profile_str(self) -> str:
        """L2每日完整画像: 委托+成交+大单+盘口 四模块"""
        try:
            with get_conn() as conn:
                cur = conn.cursor()
                # 优先今天, 无数据则取最近一天
                from core.l2_pg import fetchone
                row = fetchone("""SELECT trade_date,order_total,order_buy_amount,order_sell_amount,order_buy_ratio,
                    trans_total,trans_buy_amount,trans_sell_amount,trans_buy_ratio,
                    big_order_net,big_order_pct,big_trans_net,
                    avg_buy_price,avg_sell_price,price_spread,pressure_score,pressure_label,
                    data_completeness,total_amount
                    FROM l2_daily_summary WHERE code=%s ORDER BY trade_date DESC LIMIT 1""", (self.code,))
            if not row or not row[1]:  # 无数据→走ClickHouse回退
                from core.l2_fallback import l2_fallback_summary_str
                fb = l2_fallback_summary_str(self.code)
                if fb: return fb
                return self._orderbook_summary_str()
            (dt, o_t, o_buy, o_sell, o_ratio, t_t, t_buy, t_sell, t_ratio,
             big_o_net, big_o_pct, big_t_net, avg_b, avg_s, spread, score, label, comp, total) = row
            c = ''
            if o_ratio and t_ratio:
                if o_ratio > 1.3 and t_ratio < 0.9: c = ' [委托偏多成交偏空-诱多]'
                elif o_ratio < 0.7 and t_ratio > 1.3: c = ' [委托偏空成交偏多-吸筹]'
                elif o_ratio > 1.1 and t_ratio > 1.1: c = ' [委托成交一致做多]'
            lmap = {'strong_buy':'强势买','mild_buy':'偏买','neutral':'中性','mild_sell':'偏卖','strong_sell':'强势卖'}
            return 'L2画像(%s):\n委托:%d笔 买%.0fw/卖%.0fw 比%.2f\n成交:%d笔 买%.0fw/卖%.0fw 比%.2f\n大单:委托净%+.0fw(%d%%) 成交净%+.0fw\n盘口:%s(%d分) 买均价%.2f 卖%.2f 价差%.3f\n完整度:%s 总额:%.0fw%s' % (
                str(dt),
                o_t or 0, o_buy or 0, o_sell or 0, o_ratio or 0,
                t_t or 0, t_buy or 0, t_sell or 0, t_ratio or 0,
                big_o_net or 0, big_o_pct or 0, big_t_net or 0,
                lmap.get(label or 'neutral','?'), score or 0, avg_b or 0, avg_s or 0, spread or 0,
                comp or '?', total or 0, c)
        except Exception:
            pass
        return self._orderbook_summary_str()

    def _sentiment_macro_str(self) -> str:
        """情绪面+宏观 — K2.6建议:精加,去冗余"""
        parts = []
        try:
            from core.macro_indicator import get_macro
            m = get_macro()
            # 只保留上证+沪深300(K2.6要求)
            parts.append(f"大盘: 上证{m['sse']:+.2f}% 沪深300{m['csi300']:+.2f}%")
        except:
            pass
        try:
            from core.sentiment_factor import get_factor
            f = get_factor(self.code, realtime=True)
            if f and 'error' not in f:
                supply = f.get('supply_chain_signal',0)
                sector_r = f.get('sector_resonance_30m',0)
                sent = f.get('news_sent_1d',0)
                # K2.6:只推异常跳变,日常过滤
                sent_str = ''
                if abs(sent) > 0.5:
                    sent_str = f' 突发情绪:{sent:+.2f}'
                parts.append(f"情绪: sector_r={sector_r:.2f} supply_chain={supply:+.2f}{sent_str}")
        except:
            pass
        return '\n'.join(parts) if parts else ''

    def _spoof_signal_str(self) -> str:
        """委托vs成交背离检测 — 识别诱多/诱空"""
        from core.l2_pg import fetchone
        try:
            today_str = datetime.now().strftime('%Y-%m-%d')  # 两张表都用这个
            # 委托层
            b_o = fetchone("SELECT COUNT(*) FROM l2_order WHERE code=%s AND trade_date=%s AND bs_flag='B'", (self.code, today_str))[0]
            s_o = fetchone("SELECT COUNT(*) FROM l2_order WHERE code=%s AND trade_date=%s AND bs_flag='S'", (self.code, today_str))[0]
            # 成交层
            b_t = fetchone("SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='B'", (self.code, today_str))[0]
            s_t = fetchone("SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='S'", (self.code, today_str))[0]
            o_total = b_o + s_o; t_total = b_t + s_t
            if o_total == 0 or t_total == 0: return ''
            o_bs = b_o/max(s_o,1); t_bs = b_t/max(s_t,1)
            cancel = round((o_total - t_total)/max(o_total,1)*100, 1)
            div = round(o_bs - t_bs, 2)
            if div > 0.3 and cancel > 35:
                return f'委托B/S={o_bs:.2f} vs 成交B/S={t_bs:.2f} 撤单率{cancel}% 背离{div:+.2f} | 诱多!挂买单骗人,实际出货'
            elif div < -0.3 and cancel > 35:
                return f'委托B/S={o_bs:.2f} vs 成交B/S={t_bs:.2f} 撤单率{cancel}% 背离{div:+.2f} | 诱空!挂卖单压价,实际吸筹'
            elif abs(div) > 0.15:
                return f'委托B/S={o_bs:.2f} vs 成交B/S={t_bs:.2f} 背离{div:+.2f} | 需关注'
            else:
                return f'委托B/S={o_bs:.2f} vs 成交B/S={t_bs:.2f} | 一致'
        except Exception:
            return ''

    def _user_profile_context(self) -> str:
        """用户画像"""
        try:
            from core.user_profile import get_user_profile, profile_to_prompt
            p = profile_to_prompt(get_user_profile())
            return p if p else ''
        except Exception:
            pass
        return ''

    def _scenario_context(self) -> str:
        """历史相似场景（全息记忆）"""
        try:
            from core.scenario_memory import find_similar_scenarios, init_scenario_db
            init_scenario_db()
            features = [self.code, self.sector or '未知']
            if '主升' in str(self.phase): features.append('板块主升')
            similar = find_similar_scenarios(features, 2)
            if similar:
                lines = []
                for s in similar:
                    lines.append('%s曾出现相似场景→%s' % (s['name'], s['detail']))
                return '历史: ' + '; '.join(lines)
        except Exception:
            pass
        return ''

    def _news_context_str(self) -> str:
        """相关新闻: 股票代码+板块关键词+高影响力"""
        try:
            today = datetime.now().strftime('%Y-%m-%d')
            sector_kw = (self.sector or '')[:6]  # 板块关键词
            with get_conn() as conn:
                cur = conn.cursor()
                cur.execute("""
                    SELECT title, source, impact_score, sentiment FROM news_records 
                    WHERE publish_time>=? 
                    AND (title LIKE ? OR title LIKE ? OR keywords LIKE ?)
                    AND impact_score >= 80
                    ORDER BY impact_score DESC LIMIT 5
                """, (today, '%'+self.code+'%', '%'+sector_kw+'%', '%'+self.code+'%'))
                rows = cur.fetchall()
                if rows:
                    items = []
                    for title, source, impact, sentiment in rows:
                        s = '多' if sentiment=='positive' else ('空' if sentiment=='negative' else '中')
                        items.append('[%s] %s(%d分)' % (s, title[:60], impact or 0))
                    return '相关新闻(%d条): ' % len(rows) + ' | '.join(items)
        except Exception:
            pass
        return ''


# 快速入口
def build_all_rounds(code: str):
    a = K26Analyzer(code)
    return {
        'r1': a.round1_technical(),
        'r2': a.round2_capital(),
        'r3': a.round3_decision(),
        'analyzer': a
    }


def postcheck_output(code: str, k26_text: str) -> str:
    """
    对K2.6输出做盘感后置校验, 返回校验摘要。
    调用方式: 收到K2.6分析文本后, 调用此函数得到校验结果追加到输出末尾。
    """
    from core.k26_session_protocol import postcheck
    return postcheck(k26_text, code=code)


if __name__ == '__main__':
    rounds = build_all_rounds('600595')
    for k, v in rounds.items():
        if k == 'analyzer': continue
        print(f"\n{'='*60}")
        print(v)
