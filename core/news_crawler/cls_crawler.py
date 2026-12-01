"""
财联社电报爬虫模块

功能：
1. 抓取财联社7x24小时电报
2. 关键词过滤（持仓股、热点板块）
3. 飞书推送

作者：童心
创建时间：2026-04-10
"""

import re
import json
import time
import logging
import hashlib
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from dataclasses import dataclass, asdict

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


@dataclass
class NewsItem:
    """新闻条目"""
    id: str                    # 唯一ID（用于去重）
    timestamp: str             # 时间戳
    title: str                 # 标题
    content: str               # 内容
    source: str = "财联社"      # 来源
    category: str = ""         # 分类
    importance: int = 0        # 重要性评分(0-100)
    related_stocks: List[str] = None  # 相关股票代码
    url: str = ""              # 原文链接
    
    def __post_init__(self):
        if self.related_stocks is None:
            self.related_stocks = []
    
    def to_dict(self) -> Dict:
        return asdict(self)


class CLSNewsCrawler:
    """
    财联社电报爬虫
    
    使用方式：
        crawler = CLSNewsCrawler()
        news_list = crawler.fetch_latest()
        filtered = crawler.filter_by_keywords(news_list, keywords)
    """
    
    # 财联社电报页面
    TELEGRAPH_URL = "https://www.cls.cn/telegraph"
    
    # API接口（备用）
    API_URL = "https://www.cls.cn/v3/telegraph"
    
    # 请求头
    HEADERS = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        'Referer': 'https://www.cls.cn/',
    }
    
    def __init__(self, cache_file: str = None):
        """
        初始化爬虫
        
        Args:
            cache_file: 已推送新闻的缓存文件路径
        """
        self.cache_file = cache_file or "data/cls_news_cache.json"
        self.pushed_ids = self._load_cache()
        self.session = requests.Session()
        self.session.headers.update(self.HEADERS)
        
    def _load_cache(self) -> set:
        """加载已推送的新闻ID缓存"""
        try:
            import os
            if os.path.exists(self.cache_file):
                with open(self.cache_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    return set(data.get('pushed_ids', []))
        except Exception as e:
            logger.warning(f"加载缓存失败: {e}")
        return set()
    
    def _save_cache(self):
        """保存已推送的新闻ID缓存"""
        try:
            import os
            os.makedirs(os.path.dirname(self.cache_file), exist_ok=True)
            with open(self.cache_file, 'w', encoding='utf-8') as f:
                json.dump({
                    'pushed_ids': list(self.pushed_ids),
                    'updated_at': datetime.now().isoformat()
                }, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"保存缓存失败: {e}")
    
    def _generate_id(self, timestamp: str, title: str) -> str:
        """生成新闻唯一ID"""
        content = f"{timestamp}:{title}"
        return hashlib.md5(content.encode()).hexdigest()[:16]
    
    def fetch_latest(self, limit: int = 50) -> List[NewsItem]:
        """
        获取最新电报
        
        Args:
            limit: 获取条数
            
        Returns:
            List[NewsItem]: 新闻列表
        """
        try:
            response = self.session.get(
                self.TELEGRAPH_URL,
                timeout=10
            )
            response.raise_for_status()
            response.encoding = 'utf-8'
            
            return self._parse_html(response.text, limit)
            
        except requests.RequestException as e:
            logger.error(f"请求财联社失败: {e}")
            return []
        except Exception as e:
            logger.error(f"解析失败: {e}")
            return []
    
    def _parse_html(self, html: str, limit: int) -> List[NewsItem]:
        """
        解析HTML内容
        
        财联社电报页面结构：
        - 每条新闻在一个 .telegraph-item 或类似class的div中
        - 时间: .time 或 .telegraph-time
        - 内容: .content 或 .telegraph-content
        """
        soup = BeautifulSoup(html, 'html.parser')
        news_list = []
        
        # 尝试多种可能的选择器
        selectors = [
            '.telegraph-item',
            '.telegraph-list .item',
            '[class*="telegraph"]',
            '.news-item',
        ]
        
        items = []
        for selector in selectors:
            items = soup.select(selector)
            if items:
                logger.debug(f"使用选择器: {selector}, 找到 {len(items)} 条")
                break
        
        # 如果没找到特定class，尝试从文本中提取
        if not items:
            return self._extract_from_text(soup.get_text(), limit)
        
        for item in items[:limit]:
            try:
                news = self._parse_item(item)
                if news:
                    news_list.append(news)
            except Exception as e:
                logger.debug(f"解析单条新闻失败: {e}")
                continue
        
        return news_list
    
    def _parse_item(self, item) -> Optional[NewsItem]:
        """解析单条新闻元素"""
        # 提取时间
        time_elem = item.select_one('.time, .telegraph-time, [class*="time"]')
        timestamp = time_elem.get_text(strip=True) if time_elem else ""
        
        # 提取内容
        content_elem = item.select_one('.content, .telegraph-content, [class*="content"]')
        if not content_elem:
            content_elem = item
        
        content = content_elem.get_text(strip=True)
        
        # 分离标题和正文（如果有【】标记）
        title = ""
        if '【' in content and '】' in content:
            match = re.search(r'【(.+?)】', content)
            if match:
                title = match.group(1)
                content = content.replace(f"【{title}】", "").strip()
        
        if not title:
            title = content[:50] + "..." if len(content) > 50 else content
        
        # 生成ID
        news_id = self._generate_id(timestamp, title)
        
        # 提取相关股票代码
        related_stocks = self._extract_stock_codes(content)
        
        return NewsItem(
            id=news_id,
            timestamp=timestamp,
            title=title,
            content=content,
            related_stocks=related_stocks
        )
    
    def _extract_from_text(self, text: str, limit: int) -> List[NewsItem]:
        """
        从纯文本中提取新闻
        
        财联社电报格式：
        22:38:25【标题】内容 阅1234
        """
        news_list = []
        
        # 匹配时间+内容模式
        pattern = r'(\d{2}:\d{2}:\d{2})(.+?)(?=\d{2}:\d{2}:\d{2}|$)'
        matches = re.findall(pattern, text, re.DOTALL)
        
        for timestamp, content in matches[:limit]:
            content = content.strip()
            if not content or len(content) < 10:
                continue
            
            # 提取标题
            title = ""
            if '【' in content and '】' in content:
                match = re.search(r'【(.+?)】', content)
                if match:
                    title = match.group(1)
                    content = content.replace(f"【{title}】", "").strip()
            
            if not title:
                title = content[:50] + "..." if len(content) > 50 else content
            
            # 移除阅读量
            content = re.sub(r'阅[\d\.]+[万W]?\s*$', '', content).strip()
            
            news_id = self._generate_id(timestamp, title)
            related_stocks = self._extract_stock_codes(content)
            
            news_list.append(NewsItem(
                id=news_id,
                timestamp=timestamp,
                title=title,
                content=content,
                related_stocks=related_stocks
            ))
        
        return news_list
    
    def _extract_stock_codes(self, text: str) -> List[str]:
        """从文本中提取股票代码"""
        stocks = []
        
        # 匹配格式：000001.SZ、600000.SH、000001、600000
        patterns = [
            r'(\d{6})\.(SZ|SH|BJ)',
            r'(\d{6})(?=[^\d]|$)',  # 6位数字，后面非数字或结尾
        ]
        
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            for match in matches:
                if isinstance(match, tuple):
                    code = match[0]
                else:
                    code = match
                if code not in stocks:
                    stocks.append(code)
        
        return stocks
    
    def filter_new(self, news_list: List[NewsItem]) -> List[NewsItem]:
        """
        过滤掉已推送过的新闻
        
        Args:
            news_list: 新闻列表
            
        Returns:
            List[NewsItem]: 未推送过的新闻
        """
        new_items = []
        for news in news_list:
            if news.id not in self.pushed_ids:
                new_items.append(news)
                self.pushed_ids.add(news.id)
        
        if new_items:
            self._save_cache()
        
        return new_items
    
    def filter_by_keywords(
        self,
        news_list: List[NewsItem],
        keywords: List[str],
        stock_codes: List[str] = None
    ) -> List[NewsItem]:
        """
        按关键词过滤新闻
        
        Args:
            news_list: 新闻列表
            keywords: 关键词列表
            stock_codes: 股票代码列表（如 ['600010', '002261']）
            
        Returns:
            List[NewsItem]: 匹配的新闻
        """
        filtered = []
        
        for news in news_list:
            text = f"{news.title} {news.content}"
            
            # 关键词匹配
            keyword_match = any(kw in text for kw in keywords)
            
            # 股票代码匹配
            stock_match = False
            if stock_codes:
                stock_match = any(code in news.related_stocks for code in stock_codes)
                # 也检查股票名称（需要外部传入）
            
            if keyword_match or stock_match:
                # 计算重要性
                news.importance = self._calc_importance(news, keywords)
                filtered.append(news)
        
        return filtered
    
    def _calc_importance(self, news: NewsItem, keywords: List[str]) -> int:
        """计算新闻重要性评分"""
        score = 0
        text = f"{news.title} {news.content}"
        
        # 高权重关键词
        high_weight = ['涨停', '跌停', '暴涨', '暴跌', '重磅', '突发', '公告', '业绩', '并购', '重组']
        for kw in high_weight:
            if kw in text:
                score += 20
        
        # 中权重关键词
        mid_weight = ['大涨', '大跌', '突破', '跌破', '创新高', '创新低', '增持', '减持']
        for kw in mid_weight:
            if kw in text:
                score += 10
        
        # 用户关注的关键词
        for kw in keywords:
            if kw in text:
                score += 15
        
        # 有股票代码的加分
        if news.related_stocks:
            score += 10
        
        return min(score, 100)
    
    def get_unpushed_news(
        self,
        keywords: List[str] = None,
        stock_codes: List[str] = None,
        min_importance: int = 30
    ) -> List[NewsItem]:
        """
        获取未推送过的重要新闻（一站式方法）
        
        Args:
            keywords: 关注的关键词
            stock_codes: 关注的股票代码
            min_importance: 最小重要性评分
            
        Returns:
            List[NewsItem]: 需要推送的新闻
        """
        # 1. 获取最新新闻
        all_news = self.fetch_latest(limit=30)
        
        # 2. 过滤已推送的
        new_news = self.filter_new(all_news)
        
        if not new_news:
            return []
        
        # 3. 按关键词过滤
        if keywords or stock_codes:
            filtered = self.filter_by_keywords(new_news, keywords or [], stock_codes)
        else:
            filtered = new_news
        
        # 4. 按重要性筛选
        result = [n for n in filtered if n.importance >= min_importance]
        
        # 按重要性排序
        result.sort(key=lambda x: x.importance, reverse=True)
        
        return result


# 预定义的关注关键词
DEFAULT_KEYWORDS = {
    '持仓相关': ['包钢', '包钢股份', '拓维', '拓维信息'],
    '热点板块': ['AI', '人工智能', '算力', '机器人', '固态电池', '锂矿', '稀土', '钢铁'],
    '市场重大': ['降准', '降息', '加息', '美联储', '证监会', 'IPO', '退市', '熔断'],
    '政策相关': ['产业政策', '补贴', '关税', '贸易战', '中美'],
}


def format_for_feishu(news: NewsItem) -> str:
    """
    格式化为飞书消息
    
    Args:
        news: 新闻条目
        
    Returns:
        str: 飞书格式的消息
    """
    importance_emoji = "🔴" if news.importance >= 60 else "🟡" if news.importance >= 40 else "🟢"
    
    msg = f"""{importance_emoji} 【财联社电报】{news.timestamp}
━━━━━━━━━━━━━━━━━━━━━
{news.title}

{news.content}
"""
    
    if news.related_stocks:
        msg += f"\n📈 相关股票: {', '.join(news.related_stocks)}"
    
    msg += f"\n━━━━━━━━━━━━━━━━━━━━━\n💡 重要性: {news.importance}/100"
    
    return msg


# 便捷函数
def fetch_and_format(
    keywords: List[str] = None,
    stock_codes: List[str] = None,
    min_importance: int = 30
) -> List[str]:
    """
    获取并格式化新闻（供飞书推送使用）
    
    Returns:
        List[str]: 格式化后的消息列表
    """
    crawler = CLSNewsCrawler()
    news_list = crawler.get_unpushed_news(keywords, stock_codes, min_importance)
    return [format_for_feishu(news) for news in news_list]


if __name__ == "__main__":
    # 测试
    logging.basicConfig(level=logging.DEBUG)
    
    crawler = CLSNewsCrawler()
    
    print("=" * 60)
    print("财联社电报爬虫测试")
    print("=" * 60)
    
    # 获取最新新闻
    news_list = crawler.fetch_latest(limit=10)
    print(f"\n获取到 {len(news_list)} 条新闻:\n")
    
    for news in news_list[:5]:
        print(f"[{news.timestamp}] {news.title}")
        print(f"  内容: {news.content[:80]}...")
        print(f"  股票: {news.related_stocks}")
        print()
