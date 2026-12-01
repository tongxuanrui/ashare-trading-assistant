"""
新闻→池内股票匹配器 v2
三层匹配: 股票名(10) > DB概念映射(7) > 手工补充(7) > 板块关键词(5)
概念映射自动从 concept_stock_map 表加载(Tushare数据)
"""
import sqlite3
from collections import defaultdict


def load_pool():
    """加载池内股票+名称+板块"""
    from core.business_store import active_watchlist_pairs, active_sector_rows
    stocks = {
        code: {'name': name, 'sectors': []}
        for code, name in active_watchlist_pairs()
    }
    for row in active_sector_rows():
        code, sector = row['stock_code'], row['sector_name']
        if code in stocks and sector != '待更新':
            stocks[code]['sectors'].append(sector)
    return stocks


def _load_concept_map():
    """从concept_stock_map加载概念→股票"""
    db = sqlite3.connect('./data/openclaw.db', timeout=5)
    cmap = defaultdict(list)
    for r in db.execute("SELECT concept_name, stock_code FROM concept_stock_map"):
        cmap[r[0]].append(r[1])
    db.close()
    return dict(cmap) if cmap else {}

_DB_CMAP = None
def get_concept_map():
    global _DB_CMAP
    if _DB_CMAP is None: _DB_CMAP = _load_concept_map()
    return _DB_CMAP


# 手工概念映射(补充: 海外公司名/宏观事件/非标准关键词→池内股票)
MANUAL_CONCEPT = {
    '英伟达': ['601138','603019','002463','300476'], 'NVDA': ['601138','603019','300476'],
    'SpaceX': ['002149','600118'], 'GPU': ['601138','603019','300476'],
    '三星': ['601138','300476'], 'SK海力士': ['601138','300476','301308'],
    '台积电': ['601138','002463'], 'HBM': ['301308'], 'MLCC': ['002709'],
    '降息': ['601899','600111'], '加息': ['601899','600111'],
    '通胀': ['601899','600111','600206'], 'FOMC': ['601899','600111'],
    '美联储': ['601899','600111'], '中东': ['600118','600879','002149'],
    '伊朗': ['600118','600879','002149'], '制裁': ['603019','601138'],
    '碳酸锂': ['002709','300073','000762'], '固态电池': ['002709','300073'],
    '人形机器人': ['002896','603728','002747'], '具身智能': ['002896','603728'],
    '自动驾驶': ['002906'], '风电': ['002487'], '光伏': ['603690'],
    '核电': ['600179'], '特高压': ['600179'], '原油': ['603867'],
    '苹果链': ['002600','002384'], '华为链': ['002261','300170'],
}


def score_news(news_item, pool_stocks):
    """三层: 股票名(10) > 概念(7) > 板块(5)"""
    title = news_item.get('title', '')
    content = news_item.get('content', '')
    full_text = title + content
    
    matched = []; best_score = 0; reason = ''
    
    # L1: 股票名
    for code, info in pool_stocks.items():
        if info['name'] and info['name'] in full_text:
            matched.append(code)
            if best_score < 10: best_score = 10; reason = f"股票:{info['name']}"
    
    # L2a: DB概念映射
    db_map = get_concept_map()
    for concept, codes in db_map.items():
        if concept in full_text:
            for c in codes:
                if c in pool_stocks and c not in matched:
                    matched.append(c)
            if best_score < 7: best_score = 7; reason = f"概念:{concept}"
    
    # L2b: 手工补充(海外名/宏观词)
    if best_score < 7:
        for concept, codes in MANUAL_CONCEPT.items():
            if concept in full_text:
                for c in codes:
                    if c in pool_stocks and c not in matched:
                        matched.append(c)
                if best_score < 7: best_score = 7; reason = f"概念:{concept}"
    
    # L3: 板块关键词
    if best_score < 7:
        for code, info in pool_stocks.items():
            if code in matched: continue
            for sec in info.get('sectors', []):
                if sec and len(sec) >= 2 and sec in full_text:
                    matched.append(code)
                    if best_score < 5: best_score = 5; reason = f"板块:{sec}"
                    break
    
    return best_score, matched, reason


def filter_news(news_list, pool_stocks=None):
    if pool_stocks is None: pool_stocks = load_pool()
    scored = []
    for n in news_list:
        s, m, r = score_news(n, pool_stocks)
        if s > 0: scored.append((s, n, m, r))
    scored.sort(key=lambda x: (-x[0], x[3]))
    return scored, len(scored), len(news_list)


if __name__ == '__main__':
    import sys; sys.path.insert(0, '.')
    from core.news_source import get_market_news_range
    
    print("拉取周五重点新闻...")
    news = get_market_news_range('2026-06-19 09:00:00', '2026-06-19 15:00:00')
    pool = load_pool()
    scored, matched_cnt, total = filter_news(news, pool)
    print(f"\n匹配: {matched_cnt}/{total} ({matched_cnt/total*100:.0f}%)\n")
    for s, n, m, r in scored[:15]:
        t = n.get('time','')[-14:-6]
        print(f"  [{t}] {n.get('title','')[:50]}")
        print(f"     {r} → {','.join(m[:3])}")
