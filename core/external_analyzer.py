"""深度池外分析 v2: 30天全维度 + 主力行为判断"""
import sys
sys.path.insert(0,'.')
from clickhouse_driver import Client
from core.tushare_proxy import get_proxy
import tushare as ts
import os
os.environ.setdefault("NO_PROXY","*")
from datetime import datetime, timedelta
from core.l2_query import ch_security_id

ch = Client('localhost', user='hisdata127', password='', database='share')
pxy = get_proxy()
pro = ts.pro_api()

def deep_analyze(code, name):
    if code.startswith(('6','9')):
        ts_code, flow_code, l2_table, px_col = code+'.SH', ch_security_id(code), 'ngts_tick', 'Price*Volume'
    else:
        ts_code, flow_code, l2_table, px_col = code+'.SZ', ch_security_id(code), 'trans', 'TradePrice*TradeVolume'
    
    print(f"="*70)
    print(f"  {code} {name} 深度分析 (30天)")
    print(f"="*70)
    
    # ===== 1. 价格趋势 + Tushare主力 30天 =====
    days=30
    start = (datetime.now()-timedelta(days=days+5)).strftime('%Y%m%d')
    end = datetime.now().strftime('%Y%m%d')
    
    mf = pxy.moneyflow(ts_code=ts_code, start_date=start, end_date=end)
    daily = pxy.daily(ts_code=ts_code, start_date=start, end_date=end)
    
    if mf.empty or daily.empty:
        print("数据不足")
        ch.disconnect()
        return
    
    # 合并价格+主力
    daily = daily.sort_values('trade_date')
    mf = mf.sort_values('trade_date')
    # Tushare size-bucket buy/sell fields classify both order sides and
    # cannot be subtracted as active flow.  Use the published L2 net amount.
    mf['main_net'] = mf['net_mf_amount']
    
    # 找30日高低点
    closes = daily['close'].tolist()
    high_30 = max(closes[-min(30,len(closes)):])
    low_30 = min(closes[-min(30,len(closes)):])
    
    print(f"\n{'日期':<12s}{'收盘':>8s}{'涨跌':>7s}{'主力(手)':>10s}{'累计(手)':>10s}")
    print("-"*50)
    
    cum = 0
    buy_start = None
    main_days = []
    for _,r in daily.tail(days).iterrows():
        dt = str(r['trade_date'])[:10]
        close = r['close']
        pct = r['pct_chg']
        mf_row = mf[mf['trade_date']==r['trade_date']]
        net = int(mf_row['main_net'].iloc[0]) if not mf_row.empty else 0
        cum += net
        main_days.append((dt,close,pct,net,cum))
        
        # 检测主力买入起点
        if net > 0 and buy_start is None:
            # 检查前后是否也买
            pass
    
    # 找主力转向点
    buy_phase = []
    sell_phase = []
    current_phase = None
    phase_start = None
    phase_net = 0
    
    for dt,close,pct,net,cum in main_days:
        if net > 0:
            if current_phase != 'buy':
                if current_phase:
                    print(f"  >>> {phase_start}~{dt} {current_phase} 累计{phase_net:+d}手")
                current_phase = 'buy'
                phase_start = dt
                phase_net = net
            else:
                phase_net += net
        else:
            if current_phase != 'sell':
                if current_phase:
                    print(f"  >>> {phase_start}~{dt} {current_phase} 累计{phase_net:+d}手")
                current_phase = 'sell'
                phase_start = dt
                phase_net = net
            else:
                phase_net += net
    
    if current_phase:
        print(f"  >>> {phase_start}~今 {current_phase} 累计{phase_net:+d}手")
    
    print()
    
    # 打印明细
    for dt,close,pct,net,cum in main_days:
        bar = '█' if net>0 else ('▁' if net<0 else ' ')
        print(f"{dt:<12s}{close:>8.2f}{pct:>+6.1f}%{net:>+10d}{cum:>+10d} {bar}")
    
    # ===== 2. 关键指标 =====
    price_now = closes[-1]
    ma20 = sum(closes[-20:])/min(20,len(closes))
    ma20_dev = (price_now/ma20-1)*100
    range_pos = (price_now-low_30)/(high_30-low_30)*100
    
    total_main = sum(n for _,_,_,n,_ in main_days)
    buy_days = sum(1 for _,_,_,n,_ in main_days if n>0)
    sell_days = sum(1 for _,_,_,n,_ in main_days if n<0)
    
    print(f"\n{'='*50}")
    print(f"  关键指标")
    print(f"{'='*50}")
    print(f"  现价: {price_now} | 30日区间: {low_30:.2f} - {high_30:.2f}")
    print(f"  区间位置: {range_pos:.0f}% {'(低位)' if range_pos<30 else '(中位)' if range_pos<60 else '(高位)'}")
    print(f"  MA20: {ma20:.2f} | 偏离: {ma20_dev:+.1f}%")
    print(f"  30日主力: {total_main:+d}手 | 买{buy_days}天 卖{sell_days}天")
    
    # 最近5天
    last5 = sum(n for _,_,_,n,_ in main_days[-5:])
    last5_buy = sum(1 for _,_,_,n,_ in main_days[-5:] if n>0)
    print(f"  近5日主力: {last5:+d}手 | 买{last5_buy}天")
    
    # ===== 3. CH L2 每日方向 (30天) =====
    sql_l2 = f"""
    SELECT TradeDate,
        round(countIf(BuyNo > SellNo) * 100.0 / countIf(BuyNo != SellNo), 1) as buy_pct,
        round(sum(if(BuyNo > SellNo, {px_col}, 0) 
                - if(BuyNo < SellNo, {px_col}, 0)) / 1e8, 2) as net
    FROM {l2_table}
    WHERE SecurityID = '{code}'
    AND TradeDate >= toDate('{(datetime.now()-timedelta(days=days)).strftime('%Y-%m-%d')}')
    AND TradeDate <= toDate('2026-07-21')
    GROUP BY TradeDate ORDER BY TradeDate
    """
    
    try:
        l2_rows = ch.execute(sql_l2)
        if l2_rows:
            print(f"\n{'='*50}")
            print(f"  CH L2 每日方向")
            print(f"{'='*50}")
            for r in l2_rows:
                bar = '█'*int(abs(r[1]-50)/2) if r[1] else ''
                side = '买' if r[1] and r[1]>52 else ('卖' if r[1] and r[1]<48 else '平')
                print(f"  {r[0]} B%={r[1]}% net={r[2]} {side} {bar}")
    except Exception as e:
        print(f"  CH L2: {e}")
    
    ch.disconnect()
    
    # ===== 4. 近7日CH L2细化分析 =====
    print(f"\n{'='*50}")
    print(f"  近7日 L2 细化")
    print(f"{'='*50}")
    
    l2_last7 = [r for r in (l2_rows or []) if str(r[0]) >= '2026-07-15']
    if l2_last7:
        for r in l2_last7:
            bp = r[1] if r[1] else 50
            net = r[2] if r[2] else 0
            if bp > 52:
                direction = "主动买入偏多"
            elif bp < 48:
                direction = "主动卖出偏多"
            else:
                direction = "买卖均衡"
            print(f"  {r[0]} B%={bp}% net={net} | {direction}")
        
        # 7天汇总
        avg_bp = sum(r[1] for r in l2_last7 if r[1]) / max(1, sum(1 for r in l2_last7 if r[1]))
        days_above_50 = sum(1 for r in l2_last7 if r[1] and r[1] > 50)
        print(f"\n  7日平均B%: {avg_bp:.1f}% | B%>50: {days_above_50}/{len(l2_last7)}天")
        if avg_bp > 51:
            print(f"  >>> 近7日L2整体偏买")
        elif avg_bp < 49:
            print(f"  >>> 近7日L2整体偏卖")
        else:
            print(f"  >>> 近7日L2整体均衡")
    else:
        print(f"  CH L2近7日无数据")
    
    # ===== 5. 综合判断 =====
    print(f"\n{'='*50}")
    print(f"  综合判断")
    print(f"{'='*50}")
    
    signals = []
    if last5_buy >= 4 and last5 > 0:
        signals.append("✅ 近5日主力持续买入")
    elif last5 < 0:
        signals.append("❌ 近5日主力净卖出")
    else:
        signals.append("⚠️ 近5日主力方向不明确")
    
    if range_pos < 30:
        signals.append("✅ 价格在低位区间")
    elif range_pos > 70:
        signals.append("⚠️ 价格在高位区间")
    
    if ma20_dev > -3 and ma20_dev < 3:
        signals.append("✅ MA20附近，趋势健康")
    
    if total_main > 0 and buy_days > sell_days:
        signals.append("✅ 30日整体主力净买入")
    else:
        signals.append("❌ 30日整体主力净卖出")
    
    for s in signals:
        print(f"  {s}")
    
    if last5_buy >= 4 and last5 > 0 and range_pos < 50:
        print(f"\n  >>> 主力在低位持续吸筹，趋势偏多")
    elif last5 < 0:
        print(f"\n  >>> 主力近期卖出，趋势偏空")
    else:
        print(f"\n  >>> 方向不明确，继续观察")

if __name__ == '__main__':
    if len(sys.argv) >= 2:
        deep_analyze(sys.argv[1], sys.argv[2] if len(sys.argv)>2 else sys.argv[1])
    else:
        deep_analyze('002422','科伦药业')
