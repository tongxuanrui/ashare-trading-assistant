"""RealtimeNews情绪因子 — 接入K2.6分析链路"""
import os,json,urllib.request,time
from datetime import datetime

API_KEY=os.getenv('REALTIME_NEWS_API_KEY')
BASE='https://realtime-news.top'
_cache={}
_CACHE_TTL=120  # 缓存2分钟,避免频繁请求

def get_factor(code:str,realtime:bool=False) -> dict:
    """获取单只股票情绪因子快照"""
    cache_key=f'{code}_{realtime}'
    if cache_key in _cache:
        ts,data=_cache[cache_key]
        if time.time()-ts<_CACHE_TTL:
            return data
    
    try:
        url=f'{BASE}/api/factor/{code}?api_key={API_KEY}'
        if realtime: url+='&realtime=true'
        resp=urllib.request.urlopen(url,timeout=8)
        data=json.loads(resp.read())
        factors=data.get('factors',{})
        factors['as_of']=data.get('as_of','')  # 实时模式会有as_of
        _cache[cache_key]=(time.time(),factors)
        return factors
    except Exception as e:
        return {'error':str(e)}

def get_factor_summary(code:str) -> str:
    """格式化情绪因子摘要(K2.6可直接读)"""
    f=get_factor(code)
    if 'error' in f: return ''
    lines=[]
    s1d=f.get('news_sent_1d',0)
    s3d=f.get('news_sent_3d',0)
    sr=f.get('sector_resonance_30m',0)
    macro=f.get('macro_risk_gate',0)
    flow=f.get('main_flow_ratio',0)
    overnight=f.get('overnight_carry',0)
    surprise=f.get('news_surprise_1d',0)
    
    # 情绪标签
    def label(v,hi=0.5,lo=-0.3):
        if v>hi:return '偏多'
        if v<lo:return '偏空'
        return '中性'
    
    lines.append(f'情绪因子: 日内{label(s1d)}({s1d:+.2f}) 3日{label(s3d)}({s3d:+.2f})')
    lines.append(f'板块共振:{sr:.2f} | 宏观风险:{macro:+.2f} | 主力流向:{label(flow)}({flow:+.2f})')
    if abs(overnight)>0.1: lines.append(f'⚠ 隔夜风险:{overnight:+.2f}')
    if abs(surprise)>0.5: lines.append(f'⚡ 意外度:{surprise:+.2f}(高信息量)')
    return '\n'.join(lines)

def batch_factors(codes:list) -> dict:
    """批量获取多只股票情绪因子(一次API调用)"""
    if not codes: return {}
    codes=codes[:100]
    try:
        body=json.dumps(codes).encode()  # 直接数组,不放对象里
        url=f'{BASE}/api/factor/batch?api_key={API_KEY}&realtime=false'
        req=urllib.request.Request(url,data=body,
            headers={'Content-Type':'application/json'})
        resp=urllib.request.urlopen(req,timeout=15)
        data=json.loads(resp.read())
        factors=data.get('factors',{})
        result={}
        for code,item in factors.items():
            result[code]={
                'sent_1d':item.get('news_sent_1d',0),
                'sent_3d':item.get('news_sent_3d',0),
                'sent_5d':item.get('news_sent_5d',0),
                'sector':item.get('sector_resonance_30m',0),
                'macro':item.get('macro_risk_gate',0),
                'flow':item.get('main_flow_ratio',0),
                'overnight':item.get('overnight_carry',0),
                'surprise':item.get('news_surprise_1d',0),
                'retail':item.get('retail_divergence',0),
            }
        return result
    except Exception as e:
        return {'error':str(e)}

if __name__=='__main__':
    # 测试
    for c in ['603019','002272','000762']:
        print(f'\n=== {c} ===')
        print(get_factor_summary(c))

# ---- Tushare Proxy 备用通道 ----
def tushare_proxy(api_name:str,params:dict,fields:str='') -> list:
    """通过realtime-news代理调用tushare(兜底用)"""
    try:
        body={'api_name':api_name,'params':params}
        if fields:body['fields']=fields
        url=f'{BASE}/api/quant/tushare_proxy?api_key={API_KEY}'
        req=urllib.request.Request(url,data=json.dumps(body).encode(),
            headers={'Content-Type':'application/json'})
        resp=urllib.request.urlopen(req,timeout=20)
        return json.loads(resp.read())
    except Exception as e:
        return {'error':str(e)}
