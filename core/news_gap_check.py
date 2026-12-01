"""新闻增量检测: 每小时检查当日条数,不足则扩大回补窗口"""
import sqlite3, logging
from datetime import datetime
from core.config_center import WEBHOOK
from core.notification_gateway import enqueue_webhook

from core.database import DB_PATH

# 不同时段预期最低新闻量
EXPECTED = {
    10: 500,   # 10:00应有500+
    12: 1000,  # 12:00应有1000+
    14: 2000,  # 14:00应有2000+
    15: 2500,  # 15:00收盘应有2500+
}

def check_news_gap():
    """检查当日新闻缺口,不足则触发增量拉取"""
    conn = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True)
    cur = conn.cursor()
    today = datetime.now().strftime('%Y-%m-%d')
    cur.execute("SELECT COUNT(*) FROM news_records WHERE publish_time LIKE ?", (today + '%',))
    count = cur.fetchone()[0]
    conn.close()
    
    hour = datetime.now().hour
    gap = None
    
    for h, threshold in sorted(EXPECTED.items()):
        if hour >= h and count < threshold:
            gap = (h, threshold, count, threshold - count)
    
    return {'count': count, 'hour': hour, 'gap': gap}

def incremental_backfill():
    """增量回补新闻"""
    gap_info = check_news_gap()
    
    if not gap_info['gap']:
        return {'status': 'ok', 'count': gap_info['count']}
    
    h, threshold, current, missing = gap_info['gap']
    print('GAP: %d/%d at %d:00, missing %d' % (current, threshold, h, missing))
    
    try:
        from services.news.realtime_news_api import RealtimeNewsAPI
        api = RealtimeNewsAPI()
        
        # 根据缺口大小动态调整回补窗口
        if missing > 2000:
            hours_back = 48
        elif missing > 1000:
            hours_back = 36
        else:
            hours_back = 24
        
        print('Incremental fetch: hours_back=%d' % hours_back)
        items = api.fetch_news(limit=min(missing + 500, 10000), hours_back=hours_back)
        
        # 入库(去重)
        conn = sqlite3.connect(str(DB_PATH))
        cur = conn.cursor()
        today = datetime.now().strftime('%Y-%m-%d')
        new = 0
        for item in items:
            pub = str(getattr(item, 'publish_time', ''))
            if today not in pub:
                continue
            sid = str(getattr(item, 'id', ''))
            cur.execute("SELECT id FROM news_records WHERE source_id=?", (sid,))
            if cur.fetchone():
                continue
            source = getattr(item, 'source', 'unknown')
            title = (getattr(item, 'title', '') or '')[:500]
            content = (getattr(item, 'content', '') or getattr(item, 'summary', '') or '')[:2000]
            url = getattr(item, 'url', '') or ''
            sentiment = getattr(item, 'sentiment', 'neutral') or 'neutral'
            impact = getattr(item, 'impact_score', 50) or 50
            
            cur.execute("""INSERT INTO news_records 
                (source, source_id, title, content, url, publish_time, crawl_time,
                 impact_score, sentiment, category, analyzed)
                VALUES (?,?,?,?,?,?,datetime('now','localtime'),?,?,?,?)""",
                ('realtime-news:' + source, sid, title, content, url,
                 pub, impact, sentiment, 'backfill_incremental', 0))
            new += 1
        
        conn.commit()
        conn.close()
        
        # 推送通知
        if new > 0:
            import requests
            card = {
                'msg_type': 'interactive',
                'card': {
                    'header': {'title': {'tag': 'plain_text', 'content': '新闻增量补回 [+%d]' % new}, 'template': 'yellow'},
                    'elements': [
                        {'tag': 'div', 'text': {'tag': 'lark_md', 'content': 
                            '%d:00预期%d条,实收%d条,补回%d条\n缺口%d条,回补窗口%dh' % (h,threshold,current,new,missing,hours_back)}},
                    ]
                }
            }
            enqueue_webhook(WEBHOOK, json=card, source=__name__)
        
        return {'status': 'backfilled', 'count': current, 'new': new, 'missing': missing}
    
    except Exception as e:
        return {'status': 'error', 'error': str(e)[:100]}


if __name__ == '__main__':
    result = check_news_gap()
    print('Count:', result['count'], 'Hour:', result['hour'])
    if result['gap']:
        print('Gap detected!', result['gap'])
        result2 = incremental_backfill()
        print('Backfill:', result2)
    else:
        print('No gap')
