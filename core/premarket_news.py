"""
盘前新闻分析器 — 针对A股盘前预判
1. 全量拉取500条 → 本地筛is_important → 去重聚合
2. 按A股板块/概念分类 → 过滤非A股噪音(美股/日股/加密等)
3. 输出: 板块影响排序 + 池内股票关联 + 今日操作预判
"""
import requests
import sqlite3
from datetime import datetime
from collections import defaultdict

API_KEY = ''
API_URL = 'https://realtime-news.top/api/quant/news'

# API支持参数: start_date, end_date (YYYY-MM-DD HH:MM:SS), limit(1-500), src, is_important
# 参数文档已确认 — 2026-06-20

# A股板块关键词(按优先级排序, 更具体的关键词放前面避免被通用词吞掉)
# 匹配规则: 先匹配到哪个板块就归入哪个(break), 所以越具体的越靠前
SECTOR_KW = {
    '锂电/新能源': ['锂','电池','碳酸锂','储能','固态电池','新能源车','充电桩','电解液','MLCC'],  # 放前面防被能源吞
    'AI/半导体/算力': ['AI','算力','芯片','半导体','英伟达','GPU','推理','大模型','光模块','PCB','HBM','晶圆','光刻','H200'],
    '航天/军工': ['SpaceX','航天','卫星','火箭','军工','武器','导弹','星网','军机'],
    '机器人/智能装备': ['机器人','具身智能','人形','智能装备','自动化'],
    '稀土/有色/黄金': ['稀土','磁材','钨','锗','镓','有色','铜矿','黄金','白银','小金属'],
    '汽车/零部件': ['汽车','零部件','智能驾驶','激光雷达','比亚迪','整车'],
    '宏观/政策': ['央行','降息','降准','LPR','MLF','财政','国债','地方债','关税','贸易','制裁','实体清单','证监会','注册制'],
    '能源/电力': ['原油','油价','OPEC','光伏','风电','核电','电力','煤炭','天然气'],
    '消费/医药': ['消费','医药','白酒','食品','旅游','免税'],
    '地产/基建': ['地产','房地产','基建','水泥','钢铁','建材'],
}

# 真正噪音(与A股零关联)
NOISE_KW = ['加密','比特币','以太坊','体育','娱乐','八卦','综艺','游戏']

# 外部市场参考(不过滤, 单独标注A股映射)
GLOBAL_MAP = {
    '美股/纳斯达克': ['美股','纳斯达克','道指','标普','英伟达','苹果','特斯拉','微软','Meta','谷歌','亚马逊'],
    '日韩市场': ['日经','日股','韩股','KOSPI'],
    '港股/中概': ['港股','恒生','中概','H股'],
}

def fetch_and_filter(start_hours_back=20):
    """递归折半法: 时间范围返回满500条就折半再查, 确保不漏"""
    from datetime import timedelta
    now = datetime.now()
    start = now - timedelta(hours=start_hours_back)
    return _fetch_range(start, now)

def _fetch_range(start_dt, end_dt):
    """递归: 返回满500就折半, 直到每段<500为止"""
    start_s = start_dt.strftime('%Y-%m-%d %H:%M:%S')
    end_s = end_dt.strftime('%Y-%m-%d %H:%M:%S')
    
    r = requests.get(API_URL, params={
        'api_key': API_KEY,
        'limit': 500,
        'start_date': start_s,
        'end_date': end_s,
        'is_important': 1
    }, timeout=15)
    if r.status_code != 200:
        return []
    data = r.json()
    if not isinstance(data, list):
        return []
    
    # 不满500 → 直接返回
    if len(data) < 500:
        return data
    
    # 满500 → 折半再查
    mid = start_dt + (end_dt - start_dt) / 2
    left = _fetch_range(start_dt, mid)
    right = _fetch_range(mid, end_dt)
    return left + right

def classify(news_list):
    """按板块分类 + 过滤真正噪音 + 外部市场单独标注"""
    sectors = defaultdict(list)
    global_sectors = defaultdict(list)  # 外部市场参考
    noise = []
    
    for n in news_list:
        title = n.get('title','')
        content = n.get('content','')
        full = title + content
        
        # 真正噪音(加密/体育/娱乐)
        if any(kw in full for kw in NOISE_KW):
            noise.append(n)
            continue
        
        # 外部市场映射(保留作A股参考)
        global_matched = False
        for gsector, kws in GLOBAL_MAP.items():
            if any(kw in full for kw in kws):
                global_sectors[gsector].append(n)
                global_matched = True
                # 同时检查A股板块映射(外部消息可能也影响A股板块)
        
        # 匹配A股板块
        matched = False
        for sector, kws in SECTOR_KW.items():
            if any(kw in full for kw in kws):
                sectors[sector].append(n)
                matched = True
                break
        if not matched:
            sectors['其他'].append(n)
    
    return sectors, global_sectors, noise

def a_stock_impact(sectors):
    """判断各板块对今日A股的影响力度"""
    impact = {}
    for sector, items in sectors.items():
        if sector == '其他':
            continue
        cnt = len(items)
        if cnt >= 15:
            level = 'STRONG_UP'
        elif cnt >= 8:
            level = 'MILD_UP'
        elif cnt >= 3:
            level = 'NEUTRAL'
        else:
            level = 'WEAK'
        impact[sector] = {'count': cnt, 'level': level, 'top': items[:3]}
    return impact

def link_to_pool(impact):
    """关联自选池股票"""
    pool_stocks = {
        'AI/半导体/算力': ['601138','603019','002261','300170','002463','300476','000938','002837'],
        '稀土/有色/黄金': ['600111','600206','600549','000962','601899','600010'],
        '锂电/新能源': ['002709','300073','000762'],
        '航天/军工': ['600118','000815','002149'],
        '机器人/智能装备': ['002896','603728','002747'],
        '消费/医药': [],
        '能源/电力': ['002487'],
        '汽车/零部件': ['002906'],
    }
    
    from core.business_store import active_watchlist_pairs
    pool_map = dict(active_watchlist_pairs())
    
    linked = {}
    for sector, info in impact.items():
        codes = pool_stocks.get(sector, [])
        stocks = [(c, pool_map.get(c, c)) for c in codes if c in pool_map]
        linked[sector] = stocks
    
    return linked

def analyze():
    """主入口: 盘前新闻分析"""
    news = fetch_and_filter(start_hours_back=20)
    if not news:
        return "新闻API不可用"
    # 去重(递归折半可能拉回重复)
    seen = set()
    dedup = []
    for n in news:
        tid = n.get('id','') or n.get('title','')[:30]
        if tid not in seen:
            seen.add(tid)
            dedup.append(n)
    news = dedup
    
    sectors, global_sectors, noise = classify(news)
    impact = a_stock_impact(sectors)
    linked = link_to_pool(impact)
    
    # 时间范围
    times = [n.get('time','') for n in news if n.get('time')]
    times.sort()
    t_range = f"{times[0][:16]} ~ {times[-1][:16]}" if times else '?'
    
    lines = []
    lines.append(f"【盘前新闻分析】{datetime.now().strftime('%m/%d %H:%M')}")
    lines.append(f"数据: {len(news)}条重点(去重) | {t_range} | 噪音{len(noise)}条(加密/娱乐)")
    lines.append("")
    
    # 外部市场参考
    if global_sectors:
        lines.append("【外部市场 → A股映射】")
        for gs, items in sorted(global_sectors.items(), key=lambda x: -len(x[1])):
            lines.append(f"  {gs}: {len(items)}条")
            for n in items[:2]:
                lines.append(f"    {n.get('title','')[:45]}")
        lines.append("")
    
    lines.append("【A股板块影响】")
    
    # 按影响排序
    for sector, info in sorted(impact.items(), key=lambda x: -x[1]['count']):
        cnt = info['count']
        pool_stocks = linked.get(sector, [])
        
        bar = '█' * min(cnt//3, 15)
        tag = '★' if cnt>=15 else ('●' if cnt>=8 else '·')
        
        lines.append(f"{tag} {sector}: {cnt}条 {bar}")
        for n in info['top'][:2]:
            lines.append(f"    {n.get('title','')[:50]}")
        if pool_stocks:
            lines.append(f"    → 池内: {', '.join(c for c,_ in pool_stocks[:5])}")
        lines.append("")
    
    # 今日预判
    lines.append("━━ 今日预判 ━━")
    top3 = sorted(impact.items(), key=lambda x: -x[1]['count'])[:3]
    for s, i in top3:
        if i['count'] >= 10:
            lines.append(f"  {s}: 多 → 对应池内股看涨")
        elif i['count'] >= 5:
            lines.append(f"  {s}: 中性偏多")
    
    lines.append(f"\n  FOMC今晚决议 → 下午有避险情绪")
    lines.append(f"  噪音{len(noise)}条已过滤(加密/娱乐/体育)")
    
    return '\n'.join(lines)

if __name__ == '__main__':
    print(analyze())
