#!/usr/bin/env python3
"""
v5.2输出增强器 — 自动对GREEN候选做六步深度验证
用法: python v52_deep.py
      或 v5.2跑完后自动调用
"""
import sys,io,os,json,re
sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))

def analyze_top5(green_candidates):
    """green_candidates: list of {code,name,score,price,...}"""
    from core.realtime_api import get_price_now
    from core.tushare_proxy import get_proxy
    from youzi.micro.ch import query as chq
    from core.v52_exit import compute_exit_lines, is_runner_stock
    from core.l2_pg import fetchone
    
    pro=get_proxy()
    now='2026-06-29'  # or from datetime
    
    results=[]
    for i,cand in enumerate(green_candidates[:5],1):
        code=cand.get('code','');name=cand.get('name','');score=cand.get('score',0)
        print(f'\n{"="*50}')
        print(f'  #{i} {code} {name} v5.2={score}')
        print(f'{"="*50}')
        
        # 1. rt_k
        try:
            p=get_price_now(code)
            rt=p['price'] if p else 0
            pre=p['pre_close'] if p else 0
            chg=(rt-pre)/pre*100 if pre else 0
            print(f'  rt_k: {rt} ({chg:+.1f}%)')
        except:
            rt=0;chg=0;print('  rt_k: 获取失败')
        
        # 2. L2+大单
        try:
            b=fetchone("SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND buy_no>sell_no",(code,now))[0]
            s=fetchone("SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND buy_no<sell_no",(code,now))[0]
            bp=b/(b+s)*100 if b+s else 0
            big_b=fetchone("SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND buy_no>sell_no AND trade_volume>=5000",(code,now))[0]
            big_s=fetchone("SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND buy_no<sell_no AND trade_volume>=5000",(code,now))[0]
            bbp=big_b/(big_b+big_s)*100 if big_b+big_s else 0
            print(f'  L2: 买{bp:.0f}% 大单B{big_b}S{big_s}({bbp:.0f}%)')
        except: print('  L2: 数据不足')
        
        # 3. CH
        try:
            tbl='ngts_tick' if code.startswith('6') else 'trans'
            col='Price*Volume' if code.startswith('6') else 'TradePrice*TradeVolume'
            rows=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} WHERE SecurityID='{code}' AND TradeDate=addDays(today(),0)")
            ch_today=float(rows[0][0] or 0) if rows and rows[0] else 0
            rows=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} WHERE SecurityID='{code}' AND TradeDate>=addDays(today(),-5)")
            ch5=float(rows[0][0] or 0) if rows and rows[0] else 0
            rows=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} WHERE SecurityID='{code}' AND TradeDate>=addDays(today(),-30)")
            ch30=float(rows[0][0] or 0) if rows and rows[0] else 0
            print(f'  CH: 今日{ch_today:+.1f}亿 5日{ch5:+.1f}亿 30日{ch30:+.1f}亿')
        except: print('  CH: 查询失败')
        
        # 4. MA
        try:
            ts=f'{code}.SH' if code.startswith('6') else f'{code}.SZ'
            df=pro.daily(ts_code=ts,limit=25)
            if df is not None and len(df)>=20:
                df=df.sort_values('trade_date')
                cls=[float(r['close']) for _,r in df.iterrows()]
                ma20=sum(cls[-20:])/20
                pma=(rt-ma20)/ma20*100 if rt else 0
                print(f'  MA20: MA{pma:+.0f}%')
        except: pass
        
        # 5. v52
        try:
            lines=compute_exit_lines(rt or float(cand.get('price',0)))
            print(f'  v52: 止损{lines["hard_stop"]} 移止{lines["trail_arm"]}')
        except: pass
        
        # 6. conclusion placeholder
        results.append({'code':code,'name':name,'score':score,'rt':rt,'bp':bp,'bbp':bbp})
    
    return results

if __name__=='__main__':
    # 测试
    test=[{'code':'600703','name':'三安光电','score':80,'price':21.73}]
    analyze_top5(test)
