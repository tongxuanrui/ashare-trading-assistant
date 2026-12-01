# -*- coding: utf-8 -*-
"""
新闻推送守护 v4 — 简洁三段式，每15分钟一条聚合消息
"""
import sys, time, re
from collections import defaultdict
sys.path.insert(0, '.')

from core.news_source import get_market_news
from core.feishu_bot import send_text_message
from datetime import datetime

INTERVAL = 900
DB_PATH = './data/openclaw.db'
pushed_ids = set()

def _init_news_records():
    try:
        import sqlite3
        db = sqlite3.connect(DB_PATH, timeout=10)
        db.execute("""
            CREATE TABLE IF NOT EXISTS news_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nid VARCHAR(255) UNIQUE NOT NULL,
                title TEXT,
                summary TEXT,
                content TEXT,
                source VARCHAR(100),
                keywords VARCHAR(500),
                pool_stocks VARCHAR(200),
                published_at TIMESTAMP,
                pushed INTEGER DEFAULT 0,
                hermes_ok INTEGER DEFAULT 0,
                hermes_note TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.commit()
        db.close()
        print("news_records table initialized")
    except Exception as e:
        print(f"news_records init error: {e}")

# 从DB恢复已推送ID (重启不重发)
def _load_pushed_ids():
    try:
        import sqlite3
        db = sqlite3.connect('./data/stock_scanner.db', timeout=5)
        db.execute("CREATE TABLE IF NOT EXISTS pushed_news_ids (nid TEXT PRIMARY KEY, pushed_at TEXT)")
        rows = db.execute("SELECT nid FROM pushed_news_ids ORDER BY pushed_at DESC LIMIT 5000").fetchall()
        loaded = {r[0] for r in rows}
        db.close()
        return loaded
    except:
        return set()

def _save_pushed_id(nid, news_dict=None):
    try:
        import sqlite3
        from datetime import datetime
        db = sqlite3.connect('./data/stock_scanner.db', timeout=5)
        db.execute("INSERT OR IGNORE INTO pushed_news_ids (nid, pushed_at) VALUES (?,?)",
                   (nid, datetime.now().isoformat()))
        db.commit()
        db.close()

        if news_dict:
            _save_to_news_records(news_dict)
    except Exception as e:
        print(f"Save pushed error: {e}")

def _save_to_news_records(n):
    try:
        import sqlite3
        from datetime import datetime
        db = sqlite3.connect(DB_PATH, timeout=10)
        nid = str(n.get('id', n.get('source_id', n.get('title', ''))))
        title = n.get('title', n.get('headline', '')) or ''
        summary = n.get('summary', '') or ''
        content = n.get('content', '') or ''
        source = n.get('source', '') or ''
        keywords = n.get('keywords', '') or ''
        if isinstance(keywords, list):
            keywords = ','.join(keywords)
        pool_stocks = n.get('pool_stocks', '') or ''
        if isinstance(pool_stocks, list):
            pool_stocks = ','.join(pool_stocks)
        published_at = n.get('published_at', n.get('pub_date', '')) or ''
        url = n.get('url', '') or ''
        now_ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        db.execute("""
            INSERT OR IGNORE INTO news_records 
            (nid, title, summary, content, source, keywords, pool_stocks,
             published_at, url, created_at, source_id, pushed)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,1)
        """, (nid, title, summary, content, source, keywords, pool_stocks,
              published_at, url, now_ts, nid))
        db.commit()
        db.close()
    except Exception as e:
        print(f"Save cache error: {e}")

pushed_ids = _load_pushed_ids()

# 分类规则
CATEGORIES = {
    '宏观': r'(美联储|加息|降息|通胀|CPI|利率|国债|央行|货币政策|非农|GDP|PMI)',
    '美股': r'(美股|纳斯达克|标普|道琼斯|纳指|道指|英伟达|NVDA|AAPL|TSLA|META|微软|谷歌)',
    '板块': r'(芯片|半导体|AI|算力|新能源|光伏|锂电|机器人|军工|医药|消费|有色|稀土|黄金|原油|铜)',
    '地缘': r'(关税|制裁|冲突|战争|谈判|协议|脱钩|出口管制)',
}

def classify(title):
    for cat, pattern in CATEGORIES.items():
        if re.search(pattern, title):
            return cat
    return '其他'

def run():
    print(f"[{datetime.now().strftime('%H:%M:%S')}] News daemon v4 started (condensed)")
    _init_news_records()
    
    while True:
        try:
            news = get_market_news(200)
            
            # v5: 采集即写入 不过滤 Hermes负责评分
            new_items = []
            for n in (news or []):
                nid = str(n.get('id', n.get('source_id', n.get('title', ''))))
                if nid and nid not in pushed_ids:
                    new_items.append(n)
                    pushed_ids.add(nid)
                    _save_pushed_id(nid, n)  # 持久化到news_records
            
            if not new_items:
                time.sleep(INTERVAL)
                continue
            
            # 归类 + 分类内去重(相似度>75%的合并)
            groups_raw = defaultdict(list)
            for n in new_items:
                title = n.get('title', n.get('headline', ''))
                cat = classify(title)
                groups_raw[cat].append(title[:80])
            
            # 同类去重: 相似>75%只保留第一条
            groups = {}
            for cat, titles in groups_raw.items():
                unique = []
                for t1 in titles:
                    dup = False
                    for t2 in unique:
                        import difflib
                        if difflib.SequenceMatcher(None, t1[:50], t2[:50]).ratio() > 0.75:
                            dup = True
                            break
                    if not dup:
                        unique.append(t1)
                groups[cat] = unique
            
            
            # 多源交叉验证: 同主题+不同来源>=2 → 多方确认
            import difflib
            all_items = list(enumerate(new_items))
            verified = set()
            for i, n1 in all_items:
                t1 = n1.get('title','')
                s1 = n1.get('source','')
                for j, n2 in all_items:
                    if i >= j: continue
                    t2 = n2.get('title','')
                    s2 = n2.get('source','')
                    # 必须是不同来源
                    if s1 == s2 or not s1 or not s2:
                        continue
                    # 标题相似度>65%
                    if difflib.SequenceMatcher(None, t1[:60], t2[:60]).ratio() > 0.65:
                        verified.add(i); verified.add(j)
            
            # 拼一条聚合消息
            now_str = datetime.now().strftime('%H:%M')
            total_verified = len(verified)
            lines = [f"[要闻 {now_str}]" if total_verified == 0 else f"[要闻 {now_str} | {total_verified}条多方确认 ✓]"]
            
            for cat in ['宏观', '美股', '板块', '地缘', '其他']:
                if cat in groups:
                    items = groups[cat]
                    cat_emoji = {'宏观':'🌍','美股':'🇺🇸','板块':'📊','地缘':'⚡','其他':'📌'}[cat]
                    lines.append(f"")
                    lines.append(f"{cat_emoji} {cat}:")
                    # 打勾的优先且不限量, 不打勾的每类最多2条
                    shown = 0
                    verified_shown = 0
                    for idx, t in enumerate(items):
                        if shown >= 5: break
                        brief = re.sub(r'^[^：:]*[：:]', '', t)[:60]
                        mark = ' ✓' if idx in verified else ''
                        if mark:
                            lines.append(f"  · {brief}{mark}")
                            verified_shown += 1
                            shown += 1
                    for idx, t in enumerate(items):
                        if shown >= 5: break
                        if idx in verified: continue
                        brief = re.sub(r'^[^：:]*[：:]', '', t)[:60]
                        lines.append(f"  · {brief}")
                        shown += 1
            
            lines.append(f"\n共{len(new_items)}条重点 | {now_str}")
            
            # 池子影响分析(核心: 看新闻对持仓的影响)
            impact_added = False
            try:
                from core.news_impact import analyze_impact, format_impact_line
                cat_counts = {cat: len(items) for cat, items in groups.items()}
                impact = analyze_impact(cat_counts)
                if impact:
                    impact_line = format_impact_line(impact)
                    if impact_line:
                        lines.append(impact_line)
                        impact_added = True
            except Exception:
                pass
            
            # 如果池子没有受影响股, 说明当前新闻跟持仓无关
            if not impact_added:
                lines.append("\n[当前新闻与持仓池无直接关联]")
            msg = '\n'.join(lines)
            # 推送由Hermes负责 此处只采集不推送
            # send_text_message(msg)
            print(f"[{now_str}] Collected {len(new_items)} items (push: off)")
            
            print(f"[{now_str}] Pushed {len(new_items)} items | {matched_cnt if 'matched_cnt' in dir() else '?'} pool-filtered")
        
        except Exception as e:
            print(f"Error: {e}")
            time.sleep(30)
        
        time.sleep(INTERVAL)

if __name__ == '__main__':
    run()
