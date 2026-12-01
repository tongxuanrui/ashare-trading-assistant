# 情绪因子全维度利用模块
# 把realtime-news.top返回的每个字段都用上
import requests,json

API_KEY=''
BASE='https://realtime-news.top/api'

def full_sentiment(code):
    """单股全维度情绪快照"""
    r=requests.get(f'{BASE}/factor/{code}',params={'api_key':API_KEY,'realtime':'true'},timeout=5)
    if r.status_code!=200: return None
    f=r.json().get('factors',{})
    return {
        # 1. 情绪方向 (多时段)
        '方向': {
            '5m': f.get('news_sent_5m',0),
            '30m': f.get('news_sent_30m',0),
            '1d': f.get('news_sent_1d',0),
            '3d': f.get('news_sent_3d',0),
        },
        # 2. 情绪质量 (可信度)
        '质量': {
            '新颖度': f.get('news_novelty_30m',0),    # >0.5=新信息
            '确认度': f.get('news_confirm_30m',0),    # >0.5=多方验证
            '意外度': f.get('news_surprise_1d',0),    # >0.3=超预期
            '事件数': f.get('unique_event_count_30m',0),  # >3=密集关注
        },
        # 3. 风险维度
        '风险': {
            '宏观': f.get('macro_risk_gate',0),       # <0=宏观风险
            '隔夜': f.get('overnight_carry',0),       # <0=隔夜风险高
            '板块共振': f.get('sector_resonance_30m',0),  # >0.2=板块联动
        },
        # 4. 特色因子
        '特色': {
            '供应链': f.get('supply_chain_signal',0),  # >0=上下游传导
            '筹码': f.get('cyq_signal',0),           # >0=筹码集中
            '舆情': f.get('aspect_sentiment',0),      # >0=正面舆情
        }
    }

def sentiment_verdict(s):
    """全维度情绪判定: 强烈看好/偏多/中性/谨慎/回避"""
    if not s: return '无数据',0
    d=s['方向'];q=s['质量'];r=s['风险'];sp=s['特色']
    
    score=0;issues=[]
    
    # 方向加权
    if d['5m']>0.1: score+=2;issues.append('即时偏多')
    if d['30m']>0.1: score+=2
    if d['1d']>0.15: score+=3
    elif d['1d']<-0.1: score-=2;issues.append('日内偏空')
    if d['3d']>0.2: score+=2  # 趋势好
    
    # 质量加分
    if q['确认度']>0.5: score+=1  # 多方验证
    if q['意外度']>0.3: score+=2  # 超预期利好
    if q['事件数']>3: score+=1    # 事件密集关注
    
    # 风险扣分
    if r['宏观']<-0.7: score-=2;issues.append('宏观风险高')
    elif r['宏观']<-0.4: score-=1;issues.append('宏观偏紧')
    if r['隔夜']<-0.3: score-=1;issues.append('隔夜风险')
    if r['板块共振']>0.3: score+=2;issues.append('板块联动强')
    
    # 特色
    if sp['供应链']>0.2: score+=1  # 上下游传导
    if sp['筹码']>0.1: score+=1    # 筹码集中
    
    if score>=8: return '🔥强烈看好',score
    if score>=5: return '✅偏多',score
    if score>=2: return '🟡中性',score
    if score>=-2: return '⚠️谨慎',score
    return '❌回避',score

def batch_sentiment(codes):
    """批量全维度情绪"""
    r=requests.post(f'{BASE}/factor/batch',params={'api_key':API_KEY},json=codes,timeout=10)
    if r.status_code!=200: return {}
    factors=r.json().get('factors',{})
    results={}
    for c in codes:
        f=factors.get(c,{})
        if f:
            s={'方向':{'5m':f.get('news_sent_5m',0),'30m':f.get('news_sent_30m',0),'1d':f.get('news_sent_1d',0),'3d':f.get('news_sent_3d',0)},
               '质量':{'确认度':f.get('news_confirm_30m',0),'意外度':f.get('news_surprise_1d',0),'事件数':f.get('unique_event_count_30m',0)},
               '风险':{'宏观':f.get('macro_risk_gate',0),'隔夜':f.get('overnight_carry',0),'板块共振':f.get('sector_resonance_30m',0)}}
            v,sc=sentiment_verdict(s)
            results[c]=v
    return results

if __name__=='__main__':
    import sys,io;sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')
    # 测试
    s=full_sentiment('600703')
    v,sc=sentiment_verdict(s)
    print('三安光电:',v,'(',sc,'分)')
    s=full_sentiment('002896')
    v,sc=sentiment_verdict(s)
    print('中大力德:',v,'(',sc,'分)')
