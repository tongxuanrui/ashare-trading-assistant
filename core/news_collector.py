import sys


"""
新闻资讯采集模块 — 从财联社、东方财富等渠道获取实时新闻

核心能力：
1. 财联社电报 — 7x24 快讯/要闻/公司动态
2. 东方财富要闻 — 热点、市场异动、机构观点
3. 个股关联 — 按股票代码/名称匹配相关新闻
4. 情绪标注 — 对新闻做粗粒度利好/利空/中性分类
5. 去重 + 本地缓存 — 避免重复拉取和推送

所有新闻来自公开渠道，不编造、不预测、不篡改原文。

设计原则：
- 数据源以插件方式注册，后续可扩展（新浪、同花顺等）
- 每个数据源实现 fetch_latest() 接口
- 采集结果统一写入 SQLite news_feed 表
- 自动按关键词/代码匹配关联个股
"""

import re
import json
import time
import hashlib
import logging
from abc import ABC, abstractmethod
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


# ────────────────────────── 统一新闻结构 ──────────────────────────

class NewsItem:
    """标准化的单条新闻"""

    def __init__(self, title, content='', source='', url='',
                 pub_time=None, category='general', raw_data=None):
        self.title = title.strip()
        self.content = content.strip()
        self.source = source          # cls / eastmoney / sina ...
        self.url = url
        self.pub_time = pub_time or datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.category = category      # general / company / macro / sector / policy
        self.raw_data = raw_data
        # 自动生成
        self.news_id = self._gen_id()
        self.sentiment = 'neutral'    # positive / negative / neutral
        self.impact_score = 0         # 影响力评分 0-100
        self.impact_level = 'low'     # low / medium / high / critical
        self.related_codes = []       # 关联股票代码

    def _gen_id(self):
        """基于 source + title 生成唯一 ID，用于去重"""
        raw = f'{self.source}:{self.title}'
        return hashlib.md5(raw.encode('utf-8')).hexdigest()[:16]

    def to_dict(self):
        return {
            'news_id': self.news_id,
            'title': self.title,
            'content': self.content,
            'source': self.source,
            'url': self.url,
            'pub_time': self.pub_time,
            'category': self.category,
            'sentiment': self.sentiment,
            'impact_score': self.impact_score,
            'impact_level': self.impact_level,
            'related_codes': ','.join(self.related_codes),
            'raw_data': json.dumps(self.raw_data, ensure_ascii=False) if self.raw_data else None,
        }


# ────────────────────────── 数据源基类 ──────────────────────────

class NewsSource(ABC):
    """新闻数据源插件接口"""

    source_id = 'base'
    source_name = 'Base Source'

    @abstractmethod
    def fetch_latest(self, count=30):
        """获取最新新闻列表
        Args:
            count: 拉取条数
        Returns:
            list[NewsItem]
        """
        pass

    def fetch_by_code(self, ts_code, count=20):
        """按股票代码获取相关新闻（可选实现）"""
        return []


# ────────────────────────── 财联社数据源 ──────────────────────────

class ClsNewsSource(NewsSource):
    """财联社电报/要闻

    接口:
    - 电报(快讯): https://www.cls.cn/telegraph  (需解析或走其提供的API)
    - 要闻列表: https://www.cls.cn/depth
    - 公司新闻: 按stock标签过滤

    注意: 后续需根据实际可用API调整实现。
    先提供 framework，fetch 方法需接入实际接口后启用。
    """

    source_id = 'cls'
    source_name = '财联社'

    # 财联社电报 API（公开可用，返回 JSON）
    TELEGRAPH_API = 'https://www.cls.cn/nodeapi/updateTelegraph'
    DEPTH_API = 'https://www.cls.cn/api/depth'

    def fetch_latest(self, count=30, max_retries=2):
        """获取财联社最新电报

        Returns:
            list[NewsItem]: 标准化新闻列表
        """
        items = []
        last_error = None
        for attempt in range(max_retries + 1):
            try:
                import requests
                # 电报接口 —— 可能需要根据实际响应结构调整
                resp = requests.get(
                    self.TELEGRAPH_API,
                    params={'app': 'CailianpressWeb', 'os': 'web', 'sv': '8.4.6', 'rn': count},
                    headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.cls.cn/'},
                    timeout=10,
                )
                if resp.status_code == 200:
                    break
                logger.warning(f'财联社电报请求失败: HTTP {resp.status_code} (尝试 {attempt+1}/{max_retries+1})')
                last_error = f'HTTP {resp.status_code}'
            except Exception as e:
                logger.warning(f'财联社采集异常 (尝试 {attempt+1}/{max_retries+1}): {e}')
                last_error = str(e)
            if attempt < max_retries:
                time.sleep(2 ** attempt)  # 指数退避
        else:
            # 所有重试失败，返回空列表
            logger.error(f'财联社采集最终失败: {last_error}')
            return items

        try:
            data = resp.json()
            rolls = data.get('data', {}).get('roll_data', [])

            for r in rolls:
                title = r.get('title', '') or r.get('content', '')[:80]
                content = r.get('content', '')
                pub_ts = r.get('ctime', 0)
                pub_time = datetime.fromtimestamp(pub_ts).strftime('%Y-%m-%d %H:%M:%S') if pub_ts else ''
                url = f"https://www.cls.cn/detail/{r.get('id', '')}" if r.get('id') else ''

                # 分类
                subjects = r.get('subjects', [])
                category = 'general'
                if any('公司' in s.get('subject_name', '') for s in subjects):
                    category = 'company'
                elif any('宏观' in s.get('subject_name', '') for s in subjects):
                    category = 'macro'

                item = NewsItem(
                    title=title,
                    content=content,
                    source='cls',
                    url=url,
                    pub_time=pub_time,
                    category=category,
                    raw_data=r,
                )
                items.append(item)

        except ImportError:
            logger.error('需要安装 requests: pip install requests')
        except Exception as e:
            logger.error(f'财联社采集异常: {e}', exc_info=True)

        return items


class EastmoneyNewsSource(NewsSource):
    """东方财富要闻/快讯

    接口:
    - 全球要闻: https://newsapi.eastmoney.com/kuaixun/v1/getlist_101_ajaxResult_*
    - 个股新闻: https://search-api-web.eastmoney.com/search/jsonp (带 secuCode 参数)

    先提供 framework，具体接口参数需实测验证。
    """

    source_id = 'eastmoney'
    source_name = '东方财富'

    # 东财要闻列表 API
    NEWS_API = 'https://np-listapi.eastmoney.com/comm/web/getNewsByColumns'

    def fetch_latest(self, count=30):
        """获取东方财富最新要闻"""
        items = []
        try:
            import requests
            resp = requests.get(
                self.NEWS_API,
                params={
                    'columns': '350',     # 350=要闻
                    'pageSize': count,
                    'pageIndex': 1,
                    'client': 'web',
                },
                headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.eastmoney.com/'},
                timeout=10,
            )
            if resp.status_code != 200:
                logger.warning(f'东方财富要闻请求失败: HTTP {resp.status_code}')
                return items

            data = resp.json()
            news_list = data.get('data', {}).get('list', [])

            for r in news_list:
                title = r.get('title', '')
                content = r.get('digest', '') or r.get('content', '')
                pub_time = r.get('showTime', '') or r.get('publishDate', '')
                url = r.get('url', '') or r.get('url_unique', '')

                item = NewsItem(
                    title=title,
                    content=content,
                    source='eastmoney',
                    url=url,
                    pub_time=pub_time,
                    category='general',
                    raw_data=r,
                )
                items.append(item)

        except ImportError:
            logger.error('需要安装 requests: pip install requests')
        except Exception as e:
            logger.error(f'东方财富采集异常: {e}', exc_info=True)

        return items

    def fetch_by_code(self, ts_code, count=20):
        """按股票代码获取东方财富个股新闻"""
        items = []
        # ts_code 格式 600010.SH → secuCode 600010
        code_num = ts_code.split('.')[0]
        try:
            import requests
            resp = requests.get(
                'https://search-api-web.eastmoney.com/search/jsonp',
                params={
                    'cb': '',
                    'param': json.dumps({
                        'uid': '',
                        'keyword': code_num,
                        'type': ['cmsArticleWebOld'],
                        'pageIndex': 1,
                        'pageSize': count,
                    }),
                },
                headers={'User-Agent': 'Mozilla/5.0'},
                timeout=10,
            )
            if resp.status_code == 200:
                text = resp.text.strip()
                # 去掉 JSONP 包装
                if text.startswith('(') and text.endswith(')'):
                    text = text[1:-1]
                data = json.loads(text)
                for r in data.get('result', []):
                    item = NewsItem(
                        title=r.get('title', ''),
                        content=r.get('content', '')[:500],
                        source='eastmoney',
                        url=r.get('url', ''),
                        pub_time=r.get('date', ''),
                        category='company',
                    )
                    item.related_codes = [ts_code]
                    items.append(item)
        except Exception as e:
            logger.error(f'东方财富个股新闻采集异常: {e}', exc_info=True)

        return items


# ────────────────────────── 注册表 ──────────────────────────

_SOURCES = {}


def register_source(source_cls):
    """注册新闻数据源"""
    instance = source_cls()
    _SOURCES[instance.source_id] = instance
    return source_cls


def get_source(source_id):
    """获取指定数据源"""
    return _SOURCES.get(source_id)


def get_all_sources():
    """获取所有已注册数据源"""
    return dict(_SOURCES)


# 默认注册
register_source(ClsNewsSource)
register_source(EastmoneyNewsSource)


# ────────────────────────── 关键词 → 个股关联 ──────────────────────────

def match_related_codes(news_item, code_name_map):
    """在新闻标题+内容中匹配关联股票

    Args:
        news_item: NewsItem
        code_name_map: {ts_code: name} 映射表，来自 watchlist/holdings
    Returns:
        list[str]: 匹配到的 ts_code 列表
    """
    text = news_item.title + ' ' + news_item.content
    matched = []
    for code, name in code_name_map.items():
        if not name:
            continue
        # 按股票名称匹配（至少2字，防止误匹配）
        if len(name) >= 2 and name in text:
            matched.append(code)
            continue
        # 按代码数字部分匹配（如"600010"出现在正文中）
        code_num = code.split('.')[0]
        if len(code_num) >= 6 and code_num in text:
            matched.append(code)
    return matched


# ────────────────────────── 粗粒度情绪分类 ──────────────────────────

# 利好关键词
_POSITIVE_KW = [
    '大涨', '涨停', '新高', '突破', '利好', '增持', '回购', '买入', '上调',
    '超预期', '大单', '净流入', '加仓', '创新高', '翻倍', '大幅增长',
    '景气', '扩产', '中标', '获批', '签约', '战略合作', '业绩预增',
]

# 利空关键词
_NEGATIVE_KW = [
    '大跌', '跌停', '暴跌', '利空', '减持', '下调', '警示', '亏损',
    '违规', '处罚', '退市', '爆雷', '暴雷', '崩盘', '踩雷', '预亏',
    '下滑', '萎缩', '停产', '召回', '诉讼', '立案', '风险',
]


def classify_sentiment(news_item):
    """对新闻进行粗粒度情绪分类

    基于关键词匹配，后续可升级为模型分类。
    Returns:
        str: 'positive' / 'negative' / 'neutral'
    """
    text = news_item.title + ' ' + news_item.content
    pos_score = sum(1 for kw in _POSITIVE_KW if kw in text)
    neg_score = sum(1 for kw in _NEGATIVE_KW if kw in text)

    if pos_score > neg_score and pos_score >= 2:
        return 'positive'
    elif neg_score > pos_score and neg_score >= 2:
        return 'negative'
    elif pos_score > 0 and neg_score == 0:
        return 'positive'
    elif neg_score > 0 and pos_score == 0:
        return 'negative'
    return 'neutral'


# ────────────────────────── 影响力评分引擎 ──────────────────────────
# 目标：过滤出概率性大、对股市可能产生重大影响的消息
# 评分范围 0-100，>=60 视为高影响力
#
# 五个评分维度：
#   1. 主题权重  — 央行/政策/利率/IPO 等宏观事件天然高权重
#   2. 措辞强度  — "紧急""重磅""突发""重大"等信号词加分
#   3. 情绪极性  — 强利好/强利空比中性得分更高（市场影响更明确）
#   4. 关联度    — 关联持仓/监控池个股则相关性加分
#   5. 时效衰减  — 超过6小时的消息逐步降权

# 主题权重：哪些话题天然对大盘/个股有重大影响
_TOPIC_WEIGHTS = {
    # 宏观政策 — 直接影响大盘
    '央行': 18, '降准': 20, '降息': 20, '加息': 20, 'LPR': 18, 'MLF': 15,
    '国常会': 16, '政治局': 18, '两会': 15, '发改委': 12, '证监会': 16,
    '印花税': 20, '转融通': 15, '融资融券': 12, 'IPO': 14, '注册制': 14,
    '货币政策': 16, '财政政策': 14, '汇率': 12, '人民币': 10, '美联储': 14,
    # 行业政策
    '新能源': 8, '半导体': 8, '芯片': 8, '人工智能': 10, 'AI': 10,
    '军工': 8, '医药': 6, '房地产': 10, '碳中和': 8, '数据要素': 8,
    # 市场重大事件
    '熔断': 25, '千股跌停': 22, '千股涨停': 22, '暂停交易': 20,
    '系统性风险': 20, '强制平仓': 18, '爆仓': 16,
    # 外围影响
    '美股': 8, '纳斯达克': 6, '标普': 6, '恒生': 6, '港股': 6, '外资': 10,
    '北向资金': 12, '南向资金': 8, 'QFII': 8,
}

# 措辞信号词 — 编辑选用这些词意味着事件重要性高
_INTENSITY_KW = {
    '重磅': 12, '突发': 14, '紧急': 14, '重大': 10, '历史性': 12,
    '罕见': 10, '首次': 8, '超预期': 10, '大幅': 8, '暴': 8,
    '创纪录': 10, '全面': 8, '严禁': 8, '叫停': 10, '取消': 8,
    '放开': 8, '全线': 8, '集体': 6, '密集': 6, '加速': 6,
    '宣布': 6, '决定': 6, '批复': 6, '印发': 6, '落地': 6,
    '签署': 5, '出台': 6, '发布': 4,
}


def score_impact(news_item):
    """计算新闻影响力评分 (0-100)

    Args:
        news_item: NewsItem
    Returns:
        (int, str): (score, level)  level: low/medium/high/critical
    """
    text = news_item.title + ' ' + news_item.content
    title = news_item.title
    score = 0

    # ── 维1: 主题权重 (0-45分)
    topic_pts = 0
    for kw, w in _TOPIC_WEIGHTS.items():
        if kw in text:
            topic_pts += w
    score += min(topic_pts, 45)

    # ── 维度2: 措辞强度 (0-25分)
    intensity_pts = 0
    for kw, w in _INTENSITY_KW.items():
        if kw in title:       # 标题出现权重更高
            intensity_pts += w
        elif kw in text:
            intensity_pts += w * 0.5
    score += min(int(intensity_pts), 25)

    # ── 维度3: 情绪极性 (0-15分)
    # 强烈利好/利空比中性对市场影响更明确
    pos_hits = sum(1 for kw in _POSITIVE_KW if kw in text)
    neg_hits = sum(1 for kw in _NEGATIVE_KW if kw in text)
    sentiment_strength = max(pos_hits, neg_hits)
    if sentiment_strength >= 4:
        score += 15
    elif sentiment_strength >= 3:
        score += 12
    elif sentiment_strength >= 2:
        score += 8
    elif sentiment_strength >= 1:
        score += 4

    # ── 维度4: 关联度 (0-15分)
    if news_item.related_codes:
        n = len(news_item.related_codes)
        if n >= 3:
            score += 15   # 多股关联 → 板块级事件
        elif n >= 1:
            score += 10   # 关联持仓/监控池
    # 标题直接提及个股名字额外加分
    if news_item.category == 'company':
        score += 5

    # ── 维度5: 时效衰减 (0 ~ -15分)
    try:
        pub = datetime.strptime(news_item.pub_time, '%Y-%m-%d %H:%M:%S')
        age_hours = (datetime.now() - pub).total_seconds() / 3600
        if age_hours > 24:
            score -= 15
        elif age_hours > 12:
            score -= 10
        elif age_hours > 6:
            score -= 5
    except (ValueError, TypeError):
        pass

    score = max(0, min(score, 100))

    # 等级划分
    if score >= 80:
        level = 'critical'
    elif score >= 60:
        level = 'high'
    elif score >= 35:
        level = 'medium'
    else:
        level = 'low'

    return score, level


def filter_high_impact(news_items, min_score=35):
    """过滤出高影响力新闻

    Args:
        news_items: list[NewsItem]
        min_score: 最低影响力分数（默认35=medium以上）
    Returns:
        list[NewsItem]: 按影响力降序排列
    """
    for item in news_items:
        item.impact_score, item.impact_level = score_impact(item)
    filtered = [i for i in news_items if i.impact_score >= min_score]
    filtered.sort(key=lambda x: x.impact_score, reverse=True)
    return filtered


# ────────────────────────── 采集主入口 ──────────────────────────

def collect_all(sources=None, count=30, code_name_map=None):
    """从所有（或指定）数据源采集新闻

    Args:
        sources: 指定数据源 ID 列表，None=全部
        count: 每个源拉取条数
        code_name_map: {ts_code: name}，用于匹配关联股票

    Returns:
        list[NewsItem]: 去重后的全部新闻
    """
    if code_name_map is None:
        code_name_map = _build_code_name_map()

    source_list = _SOURCES.values()
    if sources:
        source_list = [_SOURCES[s] for s in sources if s in _SOURCES]

    all_items = []
    seen_ids = set()

    for src in source_list:
        try:
            items = src.fetch_latest(count=count)
            logger.info(f'{src.source_name} 采集到 {len(items)} 条新闻')
            for item in items:
                if item.news_id in seen_ids:
                    continue
                seen_ids.add(item.news_id)
                # 情绪分类
                item.sentiment = classify_sentiment(item)
                # 个股关联
                item.related_codes = match_related_codes(item, code_name_map)
                # 影响力评分
                item.impact_score, item.impact_level = score_impact(item)
                all_items.append(item)
        except Exception as e:
            logger.error(f'{src.source_name} 采集失败: {e}', exc_info=True)

    # 按时间倒序
    all_items.sort(key=lambda x: x.pub_time, reverse=True)
    return all_items


def collect_by_code(ts_code, count=20):
    """采集指定股票的相关新闻（跨数据源）"""
    all_items = []
    seen_ids = set()
    for src in _SOURCES.values():
        try:
            items = src.fetch_by_code(ts_code, count=count)
            for item in items:
                if item.news_id not in seen_ids:
                    seen_ids.add(item.news_id)
                    item.sentiment = classify_sentiment(item)
                    all_items.append(item)
        except Exception as e:
            logger.error(f'{src.source_name} 个股新闻采集失败: {e}')

    all_items.sort(key=lambda x: x.pub_time, reverse=True)
    return all_items


def _build_code_name_map():
    """从 DB 构建 {ts_code: name} 映射"""
    try:
        from core.database import get_watchlist_db, get_all_current_holdings
        mapping = {}
        for r in get_watchlist_db():
            if r.get('name'):
                mapping[r['code']] = r['name']
        for r in get_all_current_holdings():
            if r.get('name'):
                mapping[r['code']] = r['name']
        return mapping
    except Exception:
        return {}


# ────────────────────────── 持久化 ──────────────────────────

def save_news_to_db(news_items):
    """批量保存新闻到数据库（去重写入）

    Args:
        news_items: list[NewsItem]
    Returns:
        int: 新写入条数
    """
    from core.database import save_news_batch
    rows = [item.to_dict() for item in news_items]
    return save_news_batch(rows)


def get_recent_news(hours=24, source=None, sentiment=None, code=None):
    """查询最近的新闻

    Args:
        hours: 最近几小时
        source: 筛选数据源
        sentiment: 筛选情绪
        code: 筛选关联股票
    Returns:
        list[dict]
    """
    from core.database import query_news
    return query_news(hours=hours, source=source, sentiment=sentiment, code=code)


def get_news_summary(hours=24):
    """获取新闻摘要统计

    Returns:
        dict: {total, positive, negative, neutral, by_source, hot_codes}
    """
    from core.database import query_news
    items = query_news(hours=hours)
    summary = {
        'total': len(items),
        'positive': sum(1 for i in items if i.get('sentiment') == 'positive'),
        'negative': sum(1 for i in items if i.get('sentiment') == 'negative'),
        'neutral': sum(1 for i in items if i.get('sentiment') == 'neutral'),
        'by_source': {},
        'hot_codes': {},
        'latest_5': [],
    }
    for i in items:
        src = i.get('source', 'unknown')
        summary['by_source'][src] = summary['by_source'].get(src, 0) + 1
        for code in (i.get('related_codes') or '').split(','):
            code = code.strip()
            if code:
                summary['hot_codes'][code] = summary['hot_codes'].get(code, 0) + 1

    # 最新5条
    summary['latest_5'] = items[:5]

    # 热门股票排序
    summary['hot_codes'] = dict(
        sorted(summary['hot_codes'].items(), key=lambda x: x[1], reverse=True)[:10]
    )
    return summary
