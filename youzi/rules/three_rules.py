# -*- coding: utf-8 -*-
"""
三规则影子验证 —— 2026-06-12 回放定型（83天逐笔窗 + 11个月长窗校验）

规则（全部"次日开盘买"，T+1制度合规: D+1买入最早D+2卖出）:
  R1 进攻:  情绪=启动 且 当日大单净流入>2000万            → D+1开买, D+2开卖 (回测78.7%/+2.49%)
  R2 吸筹:  非退潮/冰点 且 大单净>2000万 且 昨日大单净>1000万
            且 当日收跌                                  → D+1开买, D+3收卖 (59.4%/+3.36%)
  R3 普涨:  情绪=启动 且 v5.2分数 65~80(新语义)           → D+1开买, D+2开卖 (71.8%/+1.59%)
  R1∩R3 双确认 → 88.6%/+3.29%(n=44, 执行单标★)。样本外预期一律打七折。
  2026-06-12深夜修正: 原"D+1开→收"口径违反T+1, 重测后D+2开卖反而更优(隔夜溢价归持有者)。

长窗校验结论(必须记住): 三规则只在"池子主题与市场情绪主线共振"时有效,
2025H2 共振断开时 R3 失效(48.7%) —— 因此每次扫描同时输出主题共振状态,
脱节时信号自动降级为 [主线脱节·仅记录]。

影子纪律: 只写 youzi.db 的 rule_shadow 表,绝不实盘、绝不写主库。
用法:
  python -m youzi.rules.three_rules scan [日期] [--dry]   # 盘后扫描(默认今天)
  python -m youzi.rules.three_rules backfill              # 回填已到期信号的真实收益
  python -m youzi.rules.three_rules stats                 # 影子战绩
  python -m youzi.rules.three_rules report [日期]          # 扫描+回填+战绩 一条龙(给心跳用)
"""
import sys
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')   # 计划任务重定向时防 gbk 崩(emoji/中文)
except Exception:
    pass
from datetime import datetime
from collections import defaultdict

from youzi.db import get_conn, main_ro
from youzi.micro.ch import query as ch_query

def _yesterday(today_str):
    from datetime import date as dt_date, timedelta
    return (dt_date.fromisoformat(today_str) - timedelta(days=1)).isoformat()

# ---- 阈值(回测定型, 改动须重新验证) ----
R1_BIG = 2e7          # 当日大单净流入(元)
R2_BIG = 2e7
R2_PBIG = 1e7         # 昨日大单净流入(元)
R3_LO, R3_HI = 65, 80
RESONANCE_STRONG = 0.25   # 近5日涨停中池子主题占比
RESONANCE_WEAK = 0.10
R1_BIG_HI = 1e8           # 高信档: >1亿超大单(2026-06-13大样本: 20cm板/主板超大单 D+2 68-76%)


# ---- 板块分档(2026-06-13大样本沪深回归定型: 大单预测力按板块分化) ----
def _board(code):
    c = str(code)[:6]
    if c[:3] == '688': return '沪科创'
    if c[:2] == '30':  return '深创业'
    if c[:1] == '6':   return '沪主板'
    if c[:1] == '0':   return '深主板'
    return '其他'


# 涨停剔除阈值(板块感知): 20cm板(科创/创业)用19.5, 10cm板用9.5
_LIMIT_PCT = {'沪科创': 19.5, '深创业': 19.5}
def _limit_pct(code): return _LIMIT_PCT.get(_board(code), 9.5)

# 大单弱预测板块: 沪主板大盘股大单=机构/指数流, 对次日无预测(实测54%/超大单反转) → R1/R2降权
_WEAK_BIG_BOARDS = {'沪主板'}

_DDL = """
CREATE TABLE IF NOT EXISTS rule_shadow (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date  TEXT NOT NULL,        -- 信号日(盘后)
    rule        TEXT NOT NULL,        -- R1/R2/R3
    code        TEXT NOT NULL,
    name        TEXT,
    stage       TEXT,                 -- 信号日情绪阶段
    resonance   TEXT,                 -- 强共振/弱共振/脱节
    score       INTEGER,              -- v5.2分数(新语义)
    big_net     REAL,                 -- 当日大单净流入(元)
    pbig_net    REAL,                 -- 昨日大单净流入(元)
    pct_chg     REAL,                 -- 信号日涨跌%
    entry_date  TEXT,                 -- 回填: 实际入场日(次交易日)
    entry_open  REAL,                 -- 回填: 入场价(次日开盘)
    ret1_oc     REAL,                 -- 回填: 次日开→收 %
    ret3_exec   REAL,                 -- 回填: 次日开→第3日收 %
    hit1        INTEGER,              -- ret1_oc>0
    hit3        INTEGER,              -- ret3_exec>0
    status      TEXT DEFAULT 'open',  -- open/filled
    source      TEXT DEFAULT 'live',  -- live/replay(补录)
    created_at  TEXT DEFAULT (datetime('now','localtime')),
    backfilled_at TEXT,
    UNIQUE(trade_date, rule, code)
);
CREATE INDEX IF NOT EXISTS idx_rs_date ON rule_shadow(trade_date);
CREATE INDEX IF NOT EXISTS idx_rs_status ON rule_shadow(status);
"""

# 板块映射与 v5.2 实盘脚本保持一字不差
SECTOR_KEYWORDS = {
    '机器人': ['机器人', '中大', '埃斯', '鸣志', '雷赛', '兆威'],
    'AI算力': ['曙光', '紫光', '汉得', '润和', '拓维', '中国软件'],
    '有色稀土': ['紫金', '黄金', '铜', '稀土', '有研', '江西'],
    '新能源': ['西藏', '天赐', '当升', '国轩', '协鑫'],
    '数据中心': ['川润', '英维', '润泽'],
    '光通信': ['亨通'], '防御': ['长江', '伊利'], '航天': ['卫星'],
    '汽车': ['华阳', '万丰'], '金融IT': ['指南'], '风电': ['大金'],
}


def _get_sector(name):
    for sec, kws in SECTOR_KEYWORDS.items():
        if any(kw in name for kw in kws):
            return sec
    return '其他'


# limit_up_history.theme 存的是行业分类(申万口径), 共振匹配用行业关键词
INDUSTRY_MAP = {
    '机器人': ['通用设备', '专用设备', '自动化设', '仪器仪表'],
    'AI算力': ['半导体', 'IT服务', '软件开发', '元件', '计算机设'],
    '数据中心': ['IT服务', '通信设备'],
    '光通信': ['通信设备', '光学光电'],
    '有色稀土': ['小金属', '工业金属', '贵金属', '金属新材', '能源金属'],
    '新能源': ['电池', '光伏设备', '电源设备', '能源金属'],
    '汽车': ['汽车零部件', '汽车整车'],
    '航天': ['航天装备', '军工电子'],
    '金融IT': ['软件开发'],
    '风电': ['风电设备'],
}


def _ensure_table():
    conn = get_conn()
    conn.executescript(_DDL)
    # 迁移保护: 若表被别处(如 v5.2 的窄版DDL)先建, 自动补齐缺列
    have = {r[1] for r in conn.execute("PRAGMA table_info(rule_shadow)")}
    for col, ddl in [('resonance', 'TEXT'), ('pbig_net', 'REAL'),
                     ('entry_open', 'REAL'), ('backfilled_at', 'TEXT'),
                     ('late_net', 'REAL'), ('ret_d2o', 'REAL'),
                     ('board', 'TEXT'), ('big_tier', 'TEXT')]:
        if col not in have:
            conn.execute(f"ALTER TABLE rule_shadow ADD COLUMN {col} {ddl}")
    conn.commit()
    conn.close()


def _pool():
    """监控池(主库只读)。"""
    out = {}
    with main_ro() as c:
        for r in c.execute("SELECT code, name FROM watchlist WHERE is_active=1"):
            out[str(r['code'])[:6]] = r['name']
    return out


def _suffix(bare):
    return bare + ('.SH' if bare.startswith(('6', '9')) else '.SZ')


def _bars(bare, limit=70):
    """K线优先走高速代理(含当日), 失败回退 youzi daily_bars。返回升序 list[dict]。"""
    try:
        from core.tushare_proxy import get_proxy
        df = get_proxy().daily(ts_code=_suffix(bare), limit=limit)
        if len(df) > 0:
            df = df.sort_values('trade_date')
            return [{'date': str(r['trade_date'])[:10],
                     'open': float(r['open']), 'high': float(r['high']),
                     'low': float(r['low']), 'close': float(r['close']),
                     'pct': float(r['pct_chg']), 'amt': float(r['amount'])}
                    for _, r in df.iterrows()]
    except Exception:
        pass
    conn = get_conn()
    rows = conn.execute(
        "SELECT trade_date, open, high, low, close, pct_chg, amount FROM daily_bars "
        "WHERE code=? ORDER BY trade_date DESC LIMIT ?", (bare, limit)).fetchall()
    conn.close()
    return [{'date': r['trade_date'], 'open': r['open'], 'high': r['high'],
             'low': r['low'], 'close': r['close'], 'pct': r['pct_chg'] or 0,
             'amt': r['amount'] or 0} for r in reversed(rows)]


def _stage(date):
    """情绪阶段: 当天→realtime-news.top API, 历史→youzi落库"""
    conn = get_conn()
    row = conn.execute("SELECT stage FROM emotion_cycle_daily WHERE trade_date=?", (date,)).fetchone()
    conn.close()
    if row and row['stage'] and row['stage'] != '未知':
        return row['stage']
    from datetime import date as dt_date
    if date == dt_date.today().isoformat():
        return _sentiment_from_api()
    return '未知'

def _sentiment_from_api():
    """从realtime-news.top /factor/batch 实时计算25只池内股情绪"""
    import requests
    API_KEY = ''
    BASE = 'https://realtime-news.top/api'
    try:
        conn = get_conn()
        pool_codes = [r[0] for r in conn.execute("SELECT code FROM watchlist WHERE is_active=1").fetchall()]
        conn.close()
    except:
        pool_codes = ['600703','000725','002463']
    
    scores = []
    try:
        r = requests.post(f'{BASE}/factor/batch',
            params={'api_key': API_KEY},
            json=pool_codes[:25], timeout=10)
        if r.status_code == 200:
            factors = r.json().get('factors', {})
            for c in pool_codes:
                f = factors.get(c, {})
                if f:
                    direction = f.get('news_sent_1d',0)*0.3 + f.get('news_sent_30m',0)*0.3 + f.get('news_sent_3d',0)*0.4
                    confirm = f.get('news_confirm_30m', 0.5)
                    macro = f.get('macro_risk_gate', 0)
                    sc = direction * confirm * max(0.5, 1 + macro)
                    scores.append(sc)
    except:
        pass
    
    if not scores:
        return '未知'
    avg = sum(scores) / len(scores)
    pos = sum(1 for s in scores if s > 0.1) / len(scores)
    if avg > 0.15 and pos > 0.3:
        return '启动'
    elif avg > 0.05:
        return '回暖'
    elif avg < -0.15:
        return '退潮'
    else:
        return '观望'


def _l2_two_days(codes, date):
    """大单净额(元)。{code: (big_今, big_昨, net_今, has_today, big_前)}
    当天→PG实时, 历史→ClickHouse保留回测"""
    codes = [str(c)[:6] for c in codes]
    rows = []
    
    # 当天/昨天 → PG (实时L2)
    from datetime import date as dt_date
    today_str = dt_date.today().isoformat()
    if date in (today_str, _yesterday(today_str)):
        try:
            import psycopg2
            pg = psycopg2.connect('host=127.0.0.1 port=5432 dbname=openclaw_l2 user=postgres password=t15868185572')
            cur = pg.cursor()
            in_list = ','.join(f"'{c}'" for c in codes)
            cur.execute(f"""
                SELECT code, trade_date::text,
                  SUM(CASE WHEN buy_no>sell_no AND trade_price*trade_volume/10000>=1000000 THEN trade_price*trade_volume/10000 ELSE 0 END)
                  - SUM(CASE WHEN buy_no<sell_no AND trade_price*trade_volume/10000>=1000000 THEN trade_price*trade_volume/10000 ELSE 0 END) as big_net,
                  SUM(CASE WHEN buy_no>sell_no THEN trade_price*trade_volume/10000 ELSE 0 END)
                  - SUM(CASE WHEN buy_no<sell_no THEN trade_price*trade_volume/10000 ELSE 0 END) as net
                FROM l2_trans
                WHERE code IN ({in_list}) AND trade_date >= '{date}'::date - 10 AND trade_date <= '{date}'
                GROUP BY code, trade_date ORDER BY code, trade_date
            """)
            rows = cur.fetchall()
            pg.close()
        except Exception:
            pass  # PG不可用→回退CH
    
    # 历史或PG失败→ClickHouse
    if not rows:
        sz = [c for c in codes if c[:1] in ('0', '3')]
        sh = [c for c in codes if c[:1] in ('6', '9')]
        for codeset, tbl, P, V, extra in [
                (sz, 'trans', 'TradePrice', 'TradeVolume', ''),
                (sh, 'ngts_tick', 'Price', 'Volume', "TickType='T' AND ")]:
            if not codeset:
                continue
            in_list = ','.join(f"'{c}'" for c in codeset)
            rows += ch_query(f"""
                SELECT SecurityID, toString(TradeDate),
                       sumIf({P}*{V}, BuyNo>SellNo AND {P}*{V}>=1000000)
                         - sumIf({P}*{V}, BuyNo<SellNo AND {P}*{V}>=1000000),
                       sumIf({P}*{V}, BuyNo>SellNo) - sumIf({P}*{V}, BuyNo<SellNo)
                FROM {tbl}
                WHERE {extra}SecurityID IN ({in_list})
                      AND TradeDate <= '{date}' AND TradeDate >= addDays(toDate('{date}'), -10)
                GROUP BY SecurityID, TradeDate ORDER BY SecurityID, TradeDate
            """)
    per = defaultdict(list)
    for c, d, big, net in rows:
        per[c].append((d, float(big or 0), float(net or 0)))
    out = {}
    for c, lst in per.items():
        lst.sort()
        has_today = bool(lst and lst[-1][0] == date)
        today = lst[-1][1] if has_today else 0.0
        net_today = lst[-1][2] if has_today else 0.0
        prev = lst[-2][1] if len(lst) >= 2 and has_today else (lst[-1][1] if lst and not has_today else 0.0)
        prev2 = lst[-3][1] if len(lst) >= 3 and has_today else 0.0   # D-2大单(用于"连续3日大单"持续档)
        out[c] = (today, prev, net_today, has_today, prev2)
    return out


def _v52_score(series, big_today, net_today=None):
    """v5.2 新语义评分(60根含当日), L2分档与实盘v5.2一致(净>5e7且大单>2e7=15)。
    series升序, 最后一根=信号日。返回(score, 各维)或None。"""
    if len(series) < 35:
        return None
    series = series[-60:]
    today = series[-1]
    close = today['close']; pct = today['pct']
    cls = [b['close'] for b in series]
    ma20 = sum(cls[-20:]) / 20
    ma60 = sum(cls[-60:]) / 60 if len(cls) >= 60 else 0
    pma20 = (close - ma20) / ma20 * 100
    amps = [(b['high'] - b['low']) / b['close'] * 100 for b in series[-5:]]
    avg_amp = sum(amps) / 5
    c_all = cls[-15:]
    diffs = [c_all[j] - c_all[j-1] for j in range(1, len(c_all))]
    g0 = sum(max(x, 0) for x in diffs[:14]) / 14
    l0 = sum(max(-x, 0) for x in diffs[:14]) / 14
    for x in diffs[14:]:
        g0 = g0*13/14 + max(x, 0)/14; l0 = l0*13/14 + max(-x, 0)/14
    rsi = 100 - 100 / (1 + g0 / max(0.01, l0))
    cm = cls[-35:]
    e12 = cm[0]; e26 = cm[0]; difs = []
    for j in range(1, len(cm)):
        e12 = cm[j]*2/13 + e12*11/13; e26 = cm[j]*2/27 + e26*25/27
        difs.append(e12 - e26)
    dif = difs[-1]; dea = difs[0]
    for x in difs[1:]:
        dea = x*2/10 + dea*8/10
    if dif > 0 and dea > 0: macd = '多头强势' if dif > dea else '多头回调'
    elif dif < 0 and dea < 0: macd = '空头反弹' if dif > dea else '空头弱势'
    else: macd = '零轴附近'
    turnover = today['amt'] * 1000 / 1e8   # 千元→亿元

    s = {}
    if -2 <= pma20 <= 2: s['ma'] = 18
    elif -5 <= pma20 < -2: s['ma'] = 15
    elif 2 < pma20 <= 5: s['ma'] = 13
    elif pma20 < -5: s['ma'] = 8
    elif pma20 > 10: s['ma'] = 5
    else: s['ma'] = 10
    if ma60 > 0 and close > ma60: s['ma'] = min(20, s['ma'] + 3)
    s['macd'] = 12 if macd == '多头强势' else 10 if macd == '多头回调' else 7 if macd == '空头反弹' else 4
    big = big_today
    net = net_today if net_today is not None else (big if big is not None else 0)
    if big is None:
        s['l2'] = 7
    elif net > 5e7 and big > 2e7: s['l2'] = 15
    elif big > 2e7: s['l2'] = 13
    elif big > 1e7: s['l2'] = 11
    elif net > 0: s['l2'] = 9
    elif net > -3e7: s['l2'] = 6
    else: s['l2'] = 3
    if avg_amp >= 7 and turnover > 5: s['amp'] = 15
    elif avg_amp >= 7: s['amp'] = 14
    elif avg_amp >= 5: s['amp'] = 10
    elif avg_amp >= 3: s['amp'] = 7
    elif avg_amp >= 2: s['amp'] = 4
    else: s['amp'] = 2
    cap = 100
    if 40 <= rsi <= 60: s['rsi'] = 15
    elif 30 <= rsi < 40: s['rsi'] = 11
    elif 60 < rsi <= 70: s['rsi'] = 10
    elif 70 < rsi <= 75: s['rsi'] = 7; cap = 80
    elif 75 < rsi <= 80: s['rsi'] = 3; cap = 70
    elif rsi > 80: s['rsi'] = 0; cap = 60
    elif rsi < 25: s['rsi'] = 2; cap = 60
    else: s['rsi'] = 8
    s['sector'] = 6   # 占位, 调用方按池内共振覆盖
    if 0.5 <= pct <= 3: s['mom'] = 10
    elif 3 < pct <= 5: s['mom'] = 8
    elif pct > 5 and big and big > 2e7: s['mom'] = 10
    elif pct > 5 and avg_amp >= 5: s['mom'] = 7
    elif pct > 5: s['mom'] = 5
    elif pct < -5: s['mom'] = 3
    else: s['mom'] = 7
    if turnover > 8 and pct > 2: s['vol'] = 5
    elif turnover > 5: s['vol'] = 4
    elif turnover > 3: s['vol'] = 3
    elif turnover > 1: s['vol'] = 2
    else: s['vol'] = 1
    return {'scores': s, 'cap': cap, 'pct': pct, 'close': close}


def theme_resonance(date):
    """池子主题 vs 近5日全市场涨停题材 → (状态, 占比, 明细)。长窗校验的命门检查。"""
    conn = get_conn()
    dates = [r[0] for r in conn.execute(
        "SELECT DISTINCT trade_date FROM limit_up_history WHERE trade_date<=? "
        "ORDER BY trade_date DESC LIMIT 5", (date,))]
    if not dates:
        conn.close()
        return ('未知', 0.0, '无涨停历史数据')
    theme_cnt = defaultdict(int)
    total = 0
    for r in conn.execute(
            f"SELECT theme FROM limit_up_history WHERE trade_date IN ({','.join('?'*len(dates))})", dates):
        t = (r['theme'] or '').strip()
        if t:
            theme_cnt[t] += 1; total += 1
    conn.close()
    if total == 0:
        return ('未知', 0.0, '题材字段为空')
    pool_kws = {kw for kws in INDUSTRY_MAP.values() for kw in kws} | set(INDUSTRY_MAP.keys())
    matched = sum(cnt for theme, cnt in theme_cnt.items()
                  if any(kw in theme for kw in pool_kws))
    pct = matched / total
    status = '强共振' if pct >= RESONANCE_STRONG else ('弱共振' if pct >= RESONANCE_WEAK else '脱节')
    top = sorted(theme_cnt.items(), key=lambda kv: -kv[1])[:5]
    detail = f"近5日涨停{total}家, 池子主题占{pct:.0%} | 热门: " + \
             ' / '.join(f"{t}×{c}" for t, c in top)
    return (status, pct, detail)


def scan(date=None, dry=False, source='live'):
    date = date or datetime.now().strftime('%Y-%m-%d')
    _ensure_table()
    pool = _pool()
    stage = _stage(date)
    reso, reso_pct, reso_detail = theme_resonance(date)
    lines = [f"【三规则影子扫描 {date}】情绪={stage} | 主题{reso}({reso_pct:.0%})",
             f"  {reso_detail}"]
    if stage == '未知':
        lines.append("  情绪未知 → 三规则全部静默(保守)")
        print('\n'.join(lines))
        return lines

    l2 = _l2_two_days(list(pool), date)
    signals = []
    day_pct = {}
    bars_cache = {}
    for bare, name in pool.items():
        bs = [b for b in _bars(bare) if b['date'] <= date]   # 截断到扫描日(支持扫历史日)
        if not bs or bs[-1]['date'] != date:
            continue   # 当日无数据(停牌/数据迟)
        bars_cache[bare] = bs
        day_pct[bare] = bs[-1]['pct']

    # 池内板块均涨幅(R3评分用, 与实盘口径一致)
    sec_members = defaultdict(list)
    for bare, p in day_pct.items():
        sec_members[_get_sector(pool[bare])].append(p)
    sec_avg = {k: sum(v)/len(v) for k, v in sec_members.items()}

    for bare, bs in bars_cache.items():
        name = pool[bare]
        pct = day_pct[bare]
        if pct >= _limit_pct(bare):
            continue   # 涨停剔除(板块感知: 20cm板19.5 / 10cm板9.5)
        big, pbig, net, has_today, pbig2 = l2.get(bare, (0.0, 0.0, 0.0, False, 0.0))
        if not has_today:
            big = None; net = None   # 当日逐笔未到 → L2相关规则对该票静默

        # R1
        if stage == '启动' and big is not None and big > R1_BIG:
            signals.append(('R1', bare, name, None, big, pbig or 0, pct))
        # R2
        if (stage not in ('退潮', '冰点') and big is not None
                and big > R2_BIG and (pbig or 0) > R2_PBIG and pct < 0):
            signals.append(('R2', bare, name, None, big, pbig or 0, pct))
        # R3 (需要v5.2分数)
        if stage == '启动':
            sc = _v52_score(bs, big, net)
            if sc:
                sec = _get_sector(name)
                if len(sec_members.get(sec, [])) >= 3:
                    vs = pct - sec_avg[sec]
                    sc['scores']['sector'] = 10 if vs > 3 else 8 if vs > 1 else 6 if vs > 0 else 4 if vs > -2 else 2
                total = sum(sc['scores'].values())   # 已回滚(2026-06-14)恢复池内板块覆盖: A/B实测带覆盖 R3+2.9pp/★+5.7pp/精英+6.8pp
                if sc['cap'] < 100:
                    total = min(total, sc['cap'])
                total = min(100, total)
                if R3_LO <= total < R3_HI:
                    signals.append(('R3', bare, name, total, big if big is not None else 0, pbig or 0, pct))

    tag = '' if reso != '脱节' else ' [主线脱节·仅记录]'
    if not signals:
        lines.append("  今日无信号" + (f"(情绪={stage}非启动, R1/R3不开火)" if stage != '启动' else ""))

    # 尾盘资金(14:30后大单净额): 回放发现它决定T+3成色(正:59%/+1.7% vs 负:43%/+0.05%)
    late_map = {}
    sig_codes = sorted({s[1] for s in signals})
    if sig_codes:
        try:
            sz_c = [c for c in sig_codes if str(c)[:1] in ('0', '3')]
            sh_c = [c for c in sig_codes if str(c)[:1] in ('6', '9')]
            for codeset, tbl, P, V, TT, extra in [
                    (sz_c, 'trans', 'TradePrice', 'TradeVolume', 'TradeTime', ''),
                    (sh_c, 'ngts_tick', 'Price', 'Volume', 'TickTime', "TickType='T' AND ")]:
                if not codeset:
                    continue
                in_c = ','.join(f"'{c}'" for c in codeset)
                for c, late in ch_query(f"""
                    SELECT SecurityID,
                           sumIf({P}*{V}*if(BuyNo>SellNo,1,-1),
                                 {P}*{V}>=1000000
                                 AND (toHour({TT})*60+toMinute({TT}))>=870)
                    FROM {tbl} WHERE {extra}SecurityID IN ({in_c}) AND TradeDate='{date}' AND BuyNo!=SellNo
                    GROUP BY SecurityID"""):
                    late_map[c] = float(late or 0)
        except Exception as e:
            lines.append(f"  (尾盘资金标注失败: {str(e)[:50]})")

    r3_codes = {s[1] for s in signals if s[0] == 'R3'}   # 中了R3 = 分数∈[65,80] 中间偏上甜区(避开"分太高=主力已收割"的过热票)
    conn = None if dry else get_conn()
    if conn:
        from youzi.shadow import core as _shadow   # 统一影子框架(只改记账, 不动选股逻辑)
        _shadow.ensure()
    for rule, bare, name, score, big, pbig, pct in sorted(signals):
        plan = 'D+1开盘买→D+2开盘卖' if rule in ('R1', 'R3') else 'D+1开盘买→D+3收盘卖'
        bd = _board(bare)
        hi = bool(big and big >= R1_BIG_HI and bd in ('深创业', '深主板', '沪科创'))
        pbig2 = (l2.get(bare) or (0.0, 0.0, 0.0, False, 0.0))[4]   # D-2大单
        sustain = hi and (pbig or 0) > R1_BIG and pbig2 > R1_BIG   # 连续3日大单(今>1亿好板块+昨/前各>2千万)=回测81.1%(D+2)
        if bd in _WEAK_BIG_BOARDS and rule in ('R1', 'R2'):
            big_tier = '弱'      # 沪主板大单弱预测(2026-06-13实测54%/超大单反转), 降权: 记录但不进执行单
        elif sustain:
            big_tier = '持续'    # 大单>1亿好板块 ∩ 连续3日大单(主力持续吸筹)=回测81.1%最强档; 可选拿到D+10(72%/+9.1%搏大)
        elif hi and bare in r3_codes:
            big_tier = '精英'    # 大单>1亿好板块 ∩ 分数[65,80] = 回测72.7%最优档(D+2开卖)
        elif hi:
            big_tier = '高信'    # 大单>1亿好板块(未中分数段), 回测~69.8%
        else:
            big_tier = '基础'
        tier_tag = {'弱': ' [沪主板·大单弱预测·降权]', '高信': ' [⚡超大单·高信]', '精英': ' [🌟精英·大单>1亿×中间偏上分]', '持续': ' [🔥持续·连续3日大单·最强档·可拿到D+10]'}.get(big_tier, '')
        late = late_map.get(bare)
        late_tag = ''
        if late is not None:
            late_tag = ' [尾盘仍在买·质量+]' if late > 0 else ' [尾盘资金撤·质量-]'
        lines.append(f"  [{rule}]{tag}{tier_tag} {name}({bare}) 大单净{(big or 0)/1e7:+.1f}千万 "
                     f"昨{(pbig or 0)/1e7:+.1f}千万 当日{pct:+.1f}%"
                     + (f" 分{score}" if score else "") + f" → {plan}{late_tag}")
        if conn:
            _shadow.record('v6.2', date, bare, conn=conn, name=name, rule=rule, tier=big_tier,
                           stage=stage, resonance=reso, score=score, big_net=big, pbig_net=pbig,
                           pct_chg=pct, late_net=late, board=bd,
                           exit_rule='D3C' if rule == 'R2' else 'D2O')
    if conn:
        conn.commit(); conn.close()
        lines.append(f"  已记录 {len(signals)} 条影子信号" if signals else "")
    if dry:
        lines.append(f"  (dry-run, 未写库, 共{len(signals)}条)")
    out = '\n'.join(l for l in lines if l)
    print(out)
    return out


def backfill():
    """回填到期信号 → 统一影子框架(D+1开买→各持有期, 主收益按 exit_rule: R1/R3=D2O, R2=D3C)。"""
    from youzi.shadow import core as _shadow
    return _shadow.backfill()


def stats():
    """v6.2 影子战绩走统一框架(strategy='v6.2'), 末尾补 R1/R2/R3 分规则明细。"""
    from youzi.shadow import core as _shadow
    out = _shadow.stats('v6.2')
    conn = get_conn()
    add = ["  ── 分规则(v6.2) ──"]
    for rule in ('R1', 'R2', 'R3'):
        r = conn.execute("SELECT COUNT(*),SUM(hit),AVG(ret) FROM shadow WHERE strategy='v6.2' AND rule=? AND status='filled'", (rule,)).fetchone()
        pend = conn.execute("SELECT COUNT(*) FROM shadow WHERE strategy='v6.2' AND rule=? AND status='open'", (rule,)).fetchone()[0]
        if r[0]:
            add.append(f"  {rule}: 已结 {r[0]}笔 胜率{r[1] / r[0] * 100:.0f}% 均{r[2]:+.2f}% | 待回填{pend}")
        else:
            add.append(f"  {rule}: 已结 0笔 | 待回填{pend}")
    add.append("  (T+1合规回测基准: R1 79%/+2.5% R2 59%/+3.4% R3 72%/+1.6%)")
    conn.close()
    add_s = '\n'.join(add); print(add_s)
    return out + '\n' + add_s


def plan(date=None):
    """明日执行单(微仓试点用, 只输出计划不下单)。
    优先用今日, 无数据则回退上一交易日。"""
    import os
    date = date or datetime.now().strftime('%Y-%m-%d')
    _ensure_table()
    from youzi.shadow import core as _shadow
    _shadow.ensure()
    conn = get_conn()
    # 主查今天, 没有则回退最新有数据的交易日
    rows = [dict(r) for r in conn.execute(
        "SELECT rule, code, name, stage, resonance, big_net, pct_chg, board, tier AS big_tier, late_net FROM shadow "
        "WHERE trade_date=? AND strategy='v6.2' ORDER BY rule, big_net DESC", (date,))]
    if not rows:
        alt = conn.execute("SELECT max(trade_date) FROM shadow WHERE strategy='v6.2' AND trade_date<?", (date,)).fetchone()
        if alt and alt[0]:
            alt_date = alt[0]
            rows = [dict(r) for r in conn.execute(
                "SELECT rule, code, name, stage, resonance, big_net, pct_chg, board, tier AS big_tier, late_net FROM shadow "
                "WHERE trade_date=? AND strategy='v6.2' ORDER BY rule, big_net DESC", (alt_date,))]
            if rows:
                date = alt_date  # 用回退日期继续
    conn.close()
    import os
    pilot_pct = os.getenv('YOUZI_PILOT_PCT', '1')
    lines = [f"【明日执行单(微仓试点) 信号日={date}】"]
    # 沪主板大单弱预测(2026-06-13大样本54%/超大单反转) → 执行单剔除, 仅留影子
    weak = [r for r in rows if r.get('big_tier') == '弱']
    rows = [r for r in rows if r.get('big_tier') != '弱']
    weak_note = f"{len(weak)}条沪主板大单信号已降权·仅影子不执行" if weak else ""
    if not rows:
        lines.append("  无可执行信号 → 明日空仓。退潮/冰点期空仓本身就是规则的一部分。"
                     + (f" ({weak_note})" if weak_note else ""))
        out = '\n'.join(lines)
        print(out)
        return out
    if rows[0]['resonance'] == '脱节':
        lines.append("  ⚠️ 主题共振=脱节 → 按纪律本执行单作废, 仅影子记录。")
        out = '\n'.join(lines)
        print(out)
        return out
    # 优先级: 精英(大单>1亿×分数段,回测72.7%) > 高信(大单>1亿,69.8%) > 多规则共振 > 其余
    rule_cnt = {}
    for r in rows:
        rule_cnt[r['code']] = rule_cnt.get(r['code'], 0) + 1
    _trank = {'持续': 0, '精英': 1, '高信': 2}
    rows.sort(key=lambda r: (_trank.get(r.get('big_tier'), 3), -rule_cnt[r['code']], r['rule']))
    seen = set()
    for r in rows:
        hi = ({'持续': ' 🔥持续·连续3日大单(最强,可拿到D+10)', '精英': ' 🌟精英·大单>1亿×中间偏上分',
               '高信': ' ⚡超大单·高信'}.get(r.get('big_tier'), '')) if r['code'] not in seen else ''
        star = ' ★多规则共振·优先' if rule_cnt[r['code']] >= 2 and r['code'] not in seen else ''
        dup = ' (同票多信号, 持有期按R2为准)' if r['code'] in seen else ''
        seen.add(r['code'])
        exit_plan = ('再隔一日(D+2)上午10:00-10:30冲高卖出(回测最优+0.5%/笔; 影子按D+2开盘记账更保守)' if r['rule'] in ('R1', 'R3')
                     else '第3个交易日收盘卖出')
        if r.get('big_tier') == '持续' and r['rule'] in ('R1', 'R3'):
            exit_plan += ' 〔持续吸筹:亦可改持有到D+10搏大,回测72%/+9.1%〕'
        ln = r.get('late_net')
        late_q = (' 尾盘仍在买·质量+' if (ln or 0) > 0 else ' ⚠尾盘资金撤·建议降仓/观望') if ln is not None else ''
        lines.append(f"  [{r['rule']}]{hi}{star} {r['name']}({r['code']}) 明日开盘买入 → {exit_plan}{late_q}{dup}")
    if weak_note:
        lines.append(f"  ({weak_note})")
    lines += [f"  纪律: 单笔≤{pilot_pct}%总资产 | 同时持仓≤2只 | 到点必走不恋战 | 不补仓不摊平",
              "  本单为影子验证期微仓试点, 连亏3笔或周胜率<50%立即停止实盘只留影子"]
    out = '\n'.join(lines)
    print(out)
    return out


def report(date=None):
    """盘后一条龙: 回填昨天 → 扫描今天 → 战绩 → 明日执行单。输出给心跳推送。"""
    parts = []
    try:
        from youzi.shadow import core as _shadow
        parts.append(f"统一影子回填 {_shadow.backfill()} 条")
    except Exception as e:
        parts.append(f"回填失败: {str(e)[:80]}")
    try:
        parts.append(scan(date))
    except Exception as e:
        parts.append(f"扫描失败: {str(e)[:80]}")
    try:
        parts.append(stats())
    except Exception as e:
        parts.append(f"战绩失败: {str(e)[:80]}")
    try:
        parts.append(plan(date))
    except Exception as e:
        parts.append(f"执行单失败: {str(e)[:80]}")
    # 哨兵 supervisor 已拆为独立计划任务(15:40)运行, 不在此内联(避免重复推送)
    return '\n\n'.join(p for p in parts if p)


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    dry = '--dry' in sys.argv
    do_push = '--push' in sys.argv   # 计划任务用: 让 report 自己推飞书(不再依赖童心转推)
    cmd = args[0] if args else 'report'
    date_arg = args[1] if len(args) > 1 else None
    if cmd == 'scan':
        scan(date_arg, dry=dry)
    elif cmd == 'backfill':
        backfill()
    elif cmd == 'stats':
        stats()
    elif cmd == 'plan':
        plan(date_arg)
    else:
        out = report(date_arg)
        if do_push and out:
            try:
                from youzi.shadow.daily_report import _push
                print(f"\n(日报已推飞书: {_push(out)})")
            except Exception as e:
                print(f"\n(日报推送失败: {str(e)[:60]})")
