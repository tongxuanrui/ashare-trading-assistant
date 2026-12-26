"""
童心新闻分析引擎 — 替代Hermes，直接管新闻

三阶段漏斗:
  ① 初筛: 关键词命中 → ~200条/天
  ② 中选: 去重+验证来源+确认关联池内股 → ~20条
  ③ 确认: 交叉验证CH+L2 → 3-5条交易信号

时间窗口(防历史干扰):
  盘前(交易日): 最近24h
  午间: 最近4h
  周末: 72h(周五~周日)
  超窗新闻→不扫 除非手动回溯特定事件
"""
import sqlite3,io,sys,time
sys.path.insert(0,'.')

DB='./data/openclaw.db'

# 池内股+板块关键词映射
POOL_KEYWORDS={
    '存储':['江波龙','德明利','兆易创新','北京君正','佰维','存储','NAND','DRAM','美光','三星','海力士'],
    '机器人':['鸣志','中大力德','埃斯顿','机器人','人形','宇树','优必选','减速器','伺服'],
    '芯片半导体':['沪电','光迅','华工','三安','中微','长电','太极','北方华创','芯片','半导体','光刻','晶圆','封测'],
    'AI算力':['中际','长飞','润和','昆仑','AI','算力','CPO','光模块','英伟达','GPU'],
    '消费电子':['领益','京东方','彩虹','立讯','果链','苹果','华为','消费电子'],
    '金融':['工商','招商','中信','东方财富','兴业证券','平安','新华','银行','券商','保险','降息','降准'],
    '有色':['紫金','洛阳','北方稀土','有色','铜','锂','稀土'],
    '宏观':['GDP','CPI','PMI','美联储','央行','降息','加息','汇率','关税','制裁','贸易战'],
    '化工材料':['南大光电','江化微','彤程新材','三孚股份','巨化股份','光刻胶','电子化学品','CMP','抛光液'],
    '军工航天':['北方长龙','中国卫星','航天电子','军工','航天','卫星','导弹','雷达'],
    '新能源':['光伏','锂电','储能','固态电池','天赐材料','当升科技'],
    '通信5G':['亨通光电','长飞光纤','5G','光通信','光纤'],
}

def scan_recent_news(hours=24):
    """扫最近N小时新闻 关联池内标的"""
    db=sqlite3.connect(DB,timeout=5)
    cutoff=f"datetime('now','-{hours} hours')"
    
    results={}
    for sector,kws in POOL_KEYWORDS.items():
        hits=[]
        for kw in kws:
            rows=db.execute(f"SELECT title,created_at,source FROM news_records WHERE (title LIKE '%{kw}%' OR content LIKE '%{kw}%') AND created_at>={cutoff} ORDER BY created_at DESC LIMIT 5").fetchall()
            for t,ts,src in rows:
                if (t,ts) not in hits:
                    hits.append((t,ts,src,kw))
        if hits:
            hits.sort(key=lambda x:x[1],reverse=True)
            results[sector]=hits[:8]
    db.close()
    return results

def check_and_backfill():
    """检测新闻缺口 自动从API补齐"""
    import requests,time as _time
    from datetime import datetime,timedelta
    db=sqlite3.connect(DB,timeout=5)
    # Check last 7 days hourly coverage
    gaps=[]
    now=datetime.now()
    for day_offset in range(1,4):  # check last 3 days
        day=(now-timedelta(days=day_offset)).strftime('%Y-%m-%d')
        cnt=db.execute("SELECT count(*) FROM news_records WHERE created_at LIKE ?",(day+'%',)).fetchone()[0]
        # <200条 in a trading day = likely gap
        if cnt<200 and day_offset<=3:
            gaps.append(day)
    if gaps:
        from core.news_source import API_KEY
        if not API_KEY:
            db.close()
            return gaps
        def fetch_range(start,end):
            """递归折半: 满500条就缩小时间窗口"""
            r=requests.get('https://realtime-news.top/api/quant/news',
                params={'api_key':API_KEY,'limit':500,'start_date':start,'end_date':end},timeout=15)
            if r.status_code!=200: return []
            news=r.json()
            if len(news)>=500:
                mid=datetime.strptime(start,'%Y-%m-%d %H:%M:%S')+(datetime.strptime(end,'%Y-%m-%d %H:%M:%S')-datetime.strptime(start,'%Y-%m-%d %H:%M:%S'))/2
                mid_str=mid.strftime('%Y-%m-%d %H:%M:%S')
                return fetch_range(start,mid_str)+fetch_range(mid_str,end)
            return news
        
        for day in gaps[:2]:
            start=f'{day} 00:00:00';end=f'{day} 23:59:59'
            try:
                news=fetch_range(start,end)
                inserted=0
                for n in news:
                        nid=str(n.get('id',''))
                        # skip if exists
                        exist=db.execute("SELECT 1 FROM news_records WHERE nid=?",(nid,)).fetchone()
                        if exist: continue
                        title=n.get('title','')[:200];content=n.get('content','')[:500]
                        source=n.get('source','');url=n.get('url','')
                        pub=n.get('published_at','')
                        db.execute("INSERT OR IGNORE INTO news_records(nid,title,content,source,url,published_at,created_at) VALUES(?,?,?,?,?,?,?)",(nid,title,content,source,url,pub,pub if pub else datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
                        inserted+=1
                db.commit()
                print(f'Backfilled {day}: {inserted} articles')
            except Exception as e: print(f'Backfill {day} failed: {e}')
    db.close()
    return gaps

def morning_brief():
    """盘前新闻简报"""
    print(f'[{time.strftime("%H:%M")}] 盘前新闻扫描\n')
    news=scan_recent_news(24)
    for sector,hits in sorted(news.items()):
        print(f'【{sector}】{len(hits)}条')
        for t,ts,src,kw in hits[:3]:
            print(f'  {ts[11:16]} [{src}] {t[:80]}')
        print()
    return news

if __name__=='__main__':
    morning_brief()
