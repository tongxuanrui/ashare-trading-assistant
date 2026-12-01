# -*- coding: utf-8 -*-
"""老妈规则标注器 — 只标注不拦截"""
import os,numpy as np
os.environ.setdefault('NO_PROXY','*')
import tushare
from datetime import datetime,timedelta

PRO=tushare.pro_api(os.environ['TUSHARE_TOKEN'])

def check_mom_rules(code, close=None):
    result={'macd_ok':False,'ma20_ok':False,'pct_to_ma20':0}
    try:
        ts=code+('.SH' if code[0]=='6' else '.SZ')
        # Tushare daily需要start_date/end_date
        end=datetime.now().strftime('%Y%m%d')
        start=(datetime.now()-timedelta(days=60)).strftime('%Y%m%d')
        df=PRO.daily(ts_code=ts,start_date=start,end_date=end)
        if df is None or len(df)<25: return result
        
        closes=[float(r['close']) for _,r in df.iterrows()]
        closes.reverse()  # tushare返回最新在前→反转为最旧在前
        
        # MA20
        ma20=np.mean(closes[-20:])
        if close is None: close=closes[-1]
        result['pct_to_ma20']=round((close/ma20-1)*100,1)
        
        # MACD 手动算(EMA)
        if len(closes)<27: return result
        ema12=closes[0]; ema26=closes[0]
        a12=2/13; a26=2/27
        difs=[]
        for i,c in enumerate(closes):
            if i==0: continue
            ema12=ema12*(1-a12)+c*a12
            ema26=ema26*(1-a26)+c*a26
            if i>=25: difs.append(ema12-ema26)
        
        if len(difs)<10: return result
        result['dif']=round(difs[-1],4)
        # DEA = EMA(last 10 DIFs)
        dea=difs[-10]
        a9=2/10
        for d in difs[-9:]: dea=dea*(1-a9)+d*a9
        result['dea']=round(dea,4)
        
        result['macd_ok']=difs[-1]>0
        result['ma20_ok']=close>=ma20
        return result
    except: return result

if __name__=='__main__':
    for code,name in [('603567','珍宝岛'),('002156','通富微电'),('600030','中信证券')]:
        r=check_mom_rules(code)
        macd='OK' if r['macd_ok'] else 'NO'
        ma20=f'+{r["pct_to_ma20"]}%' if r['ma20_ok'] else f'{r["pct_to_ma20"]}%'
        print(f'{code} {name}: MACD[{macd}] MA20[{ma20}] DIF={r.get("dif",0):.4f}')
