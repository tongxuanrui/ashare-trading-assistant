"""K2.6数据增强 — 技术指标自动注入"""
from core.indicators import calc_macd, calc_bollinger, calc_rsi, calc_atr
import tushare as ts, os, pandas as pd

pro=ts.pro_api(os.getenv('TUSHARE_TOKEN'))

def tech_indicators(code:str, days:int=30) -> str:
    """生成K2.6可读的技术指标文本"""
    ts_code=code+('.SH' if code.startswith('6') else '.SZ')
    df=pro.daily(ts_code=ts_code,limit=days)
    if df.empty: return ''
    closes=list(df['close']);closes.reverse()
    closes_s=pd.Series(closes)
    highs=list(df['high']);highs.reverse()
    highs_s=pd.Series(highs)
    lows=list(df['low']);lows.reverse()
    lows_s=pd.Series(lows)
    
    lines=[]
    # MACD
    dif,dea,bar=calc_macd(closes_s)
    macd_signal='金叉↑' if dif>dea else '死叉↓'
    lines.append('MACD: DIF=%.2f DEA=%.2f BAR=%.2f %s'%(dif,dea,bar,macd_signal))
    
    # 布林
    upper,mid,lower=calc_bollinger(closes_s)
    last_c=closes[-1];band_pos=(last_c-lower)/(upper-lower)*100 if upper!=lower else 50
    lines.append('布林: 上轨%.2f 中轨(20MA)%.2f 下轨%.2f | 现价位置:%.0f%%'%(upper,mid,lower,band_pos))
    
    # RSI
    rsi6=calc_rsi(closes_s,6);rsi14=calc_rsi(closes_s,14)
    lines.append('RSI: 6日=%.1f 14日=%.1f'%(rsi6,rsi14))
    
    # ATR止损参考
    atr=calc_atr(highs_s,lows_s,closes_s)
    lines.append('ATR(14): %.2f (日内波动参考,止损可用2×ATR=%.2f)'%(atr,atr*2))
    
    return '\n'.join(lines)

if __name__=='__main__':
    for c in ['603019','000762']:
        print('===',c,'===')
        print(tech_indicators(c))
        print()
