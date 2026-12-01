# -*- coding: utf-8 -*-
"""
板块轮动引擎 v2.0 — 简化版（今晚可用）
数据源: signals_summary(情绪TOP) + ClickHouse(L2覆盖) + 池子(实时价)
"""
import requests, json
from datetime import datetime
from collections import defaultdict
from clickhouse_driver import Client

API_KEY = ""

ch = Client(host='localhost', port=9000, user='hisdata127', password='', database='share')

print(f"=== 板块轮动引擎 v2.0 | {datetime.now():%H:%M} ===\n")

# 1. 情绪TOP200
r = requests.get("https://realtime-news.top/api/factor/signals_summary",
                 params={"api_key": API_KEY, "limit": 200}, timeout=15)
signals = r.json().get('signals', [])

# 2. 按行业分类情绪股
sector_sentiment = defaultdict(list)
for s in signals:
    code = s['stock_code']
    name = s.get('name', '?')
    sent = s.get('news_sent_1d', 0)
    sent_30m = s.get('news_sent_30m', 0)
    
    # 简易行业归类
    if code.startswith('6'):
        if any(k in name for k in ['银行','金融']): sec = '金融'
        elif any(k in name for k in ['石化','石油']): sec = '石化'
        elif any(k in name for k in ['黄金','铜','稀土','有色']): sec = '有色'
        elif any(k in name for k in ['电力']): sec = '电力'
        elif any(k in name for k in ['航发','航天','卫星']): sec = '航天'
        elif any(k in name for k in ['通信','光纤','电缆']): sec = '通信'
        elif any(k in name for k in ['药','医']): sec = '医药'
        elif any(k in name for k in ['芯片','半导体','电子']): sec = '半导体'
        elif any(k in name for k in ['汽车','车']): sec = '汽车'
        else: sec = '沪市综合'
    elif code.startswith(('000','001','002','003')):
        if any(k in name for k in ['科技','智能','机器']): sec = '科技'
        elif any(k in name for k in ['药','医']): sec = '医药'
        elif any(k in name for k in ['银行','金融']): sec = '金融'
        elif any(k in name for k in ['车','汽车']): sec = '汽车'
        else: sec = '深市综合'
    else:
        sec = '创业板'
    
    sector_sentiment[sec].append({'code': code, 'name': name, 'sent': sent, 'sent_30m': sent_30m})

# 3. L2覆盖检查
print("Step1: 情绪板块分布\n")
sector_data = []
for sec, stocks in sorted(sector_sentiment.items(), key=lambda x: len(x[1]), reverse=True):
    if len(stocks) < 2: continue
    
    avg_sent = sum(s['sent'] for s in stocks) / len(stocks)
    avg_sent_30m = sum(s['sent_30m'] for s in stocks) / len(stocks)
    up_stocks = sum(1 for s in stocks if s['sent'] > 0.01)
    
    # L2覆盖
    codes_raw = [s['code'] for s in stocks]
    codes_bare = []
    for c in codes_raw:
        if c.startswith('6'): codes_bare.append(c)
        else: codes_bare.append(c)
    
    l2_covered = 0
    for c in codes_bare[:10]:  # 抽样检查
        try:
            r = ch.execute(f"SELECT count() FROM trans WHERE SecurityID='{c}' AND TradeDate='20260604'")
            if r and r[0][0] > 0:
                l2_covered += 1
        except: pass
    l2_cov_pct = l2_covered / min(10, len(codes_bare)) * 100
    
    # 概率
    if avg_sent > 0.5 and up_stocks > len(stocks)*0.6:
        prob = '高'; prob_pct = 80
    elif avg_sent > 0 and up_stocks > len(stocks)*0.4:
        prob = '中'; prob_pct = 55
    elif avg_sent > -0.3:
        prob = '低'; prob_pct = 30
    else:
        prob = '退潮'; prob_pct = 10
    
    sector_data.append({
        'name': sec, 'count': len(stocks),
        'up': up_stocks, 'avg_sent': avg_sent, 'avg_sent_30m': avg_sent_30m,
        'l2_cov': round(l2_cov_pct, 1),
        'prob': prob, 'prob_pct': prob_pct,
        'top': stocks[:3],
    })

sector_data.sort(key=lambda x: x['prob_pct'], reverse=True)

print(f"{'板块':<12} {'股数':<5} {'涨':<4} {'均情绪':<8} {'30m情绪':<8} {'L2覆盖':<7} {'概率'}")
print('-'*65)
for s in sector_data:
    print(f"{s['name']:<12} {s['count']:<5} {s['up']:<4} {s['avg_sent']:<+8.3f} {s['avg_sent_30m']:<+8.3f} {s['l2_cov']:<6.1f}% {s['prob']}({s['prob_pct']}%)")

# 推荐
print(f"\n=== 建议 ===")
high = [s for s in sector_data if s['prob'] == '高']
if high:
    for s in high:
        top_names = ', '.join(f"{t['name']}" for t in s['top'][:3])
        print(f"  🔥 {s['name']}: {s['prob_pct']}%概率轮动 | 代表: {top_names}")
else:
    mid = [s for s in sector_data if s['prob'] == '中']
    if mid:
        top_names = ', '.join(f"{t['name']}" for t in mid[0]['top'][:3])
        print(f"  暂无高概率板块, 最优: {mid[0]['name']}({mid[0]['prob_pct']}%) | 代表: {top_names}")

print(f"\n总情绪股: {len(signals)}只 | 板块数: {len(sector_data)}")
ch.disconnect()
