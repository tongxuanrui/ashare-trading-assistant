"""
新闻过滤模块

根据用户持仓和关注列表过滤新闻
"""

import logging
from typing import List, Dict, Set
from dataclasses import dataclass

from core.news_crawler.cls_crawler import NewsItem
from core.database import get_watchlist_codes, get_current_holdings

logger = logging.getLogger(__name__)


@dataclass
class FilterConfig:
    """过滤配置"""
    # 持仓股票（自动从数据库获取）
    holdings: List[str] = None
    # 监控池股票（自动从数据库获取）
    watchlist: List[str] = None
    # 额外关注的股票
    extra_stocks: List[str] = None
    # 热点板块关键词
    sector_keywords: List[str] = None
    # 市场重大事件关键词
    market_keywords: List[str] = None
    # 最小重要性评分
    min_importance: int = 30
    
    def __post_init__(self):
        if self.holdings is None:
            self.holdings = []
        if self.watchlist is None:
            self.watchlist = []
        if self.extra_stocks is None:
            self.extra_stocks = []
        if self.sector_keywords is None:
            self.sector_keywords = []
        if self.market_keywords is None:
            self.market_keywords = []
    
    @property
    def all_stocks(self) -> List[str]:
        """获取所有关注的股票代码"""
        all_codes = set(self.holdings + self.watchlist + self.extra_stocks)
        return list(all_codes)
    
    @property
    def all_keywords(self) -> List[str]:
        """获取所有关键词"""
        return self.sector_keywords + self.market_keywords


class NewsFilter:
    """
    新闻过滤器
    
    根据持仓、监控池、热点板块等条件过滤新闻
    """
    
    # 股票名称到代码的映射（常用股票）
    STOCK_NAME_MAP = {
        # 持仓股
        '包钢股份': '600010',
        '包钢': '600010',
        '拓维信息': '002261',
        '拓维': '002261',
        # 监控池
        '有研新材': '600206',
        '有研': '600206',
        '西藏矿业': '000762',
        '西藏': '000762',
        '汉得信息': '300170',
        '汉得': '300170',
        '中国软件': '600536',
        '中科曙光': '603019',
        '中孚实业': '600595',
        '中孚': '600595',
        '中大力德': '002896',
        '紫金矿业': '601899',
        '紫金': '601899',
    }
    
    # 热点板块关键词
    SECTOR_KEYWORDS = {
        'AI算力': ['AI', '人工智能', '算力', '大模型', 'ChatGPT', 'AIGC', 'OpenAI'],
        '机器人': ['机器人', '人形机器人', '工业机器人', '减速器', '伺服电机'],
        '固态电池': ['固态电池', '半固态电池', '锂电池', '宁德时代', '比亚迪'],
        '稀土有色': ['稀土', '有色', '锂矿', '钴', '镍', '稀土永磁'],
        '钢铁': ['钢铁', '螺纹钢', '铁矿石', '宝钢', '鞍钢'],
        '半导体': ['芯片', '半导体', '光刻机', '晶圆', '中芯国际'],
        '新能源': ['新能源', '光伏', '风电', '储能', '氢能源'],
        '军工': ['军工', '国防', '航天', '航空', '船舶'],
    }
    
    # 市场重大事件关键词
    MARKET_KEYWORDS = [
        '降准', '降息', '加息', '美联储', '央行', '证监会',
        'IPO', '退市', '熔断', '停牌', '复牌',
        '贸易战', '关税', '中美', '政策', '补贴',
        '业绩', '年报', '季报', '预增', '预减',
        '涨停', '跌停', '暴涨', '暴跌', '停牌',
        '增持', '减持', '回购', '分红', '送转',
        '并购', '重组', '借壳', '资产注入', '股权转让',
    ]
    
    def __init__(self, config: FilterConfig = None):
        """
        初始化过滤器
        
        Args:
            config: 过滤配置，None则从数据库自动加载
        """
        self.config = config or self._load_config_from_db()
        self.stock_names = self._build_stock_name_map()
        
    def _load_config_from_db(self) -> FilterConfig:
        """从数据库加载配置"""
        try:
            # 获取持仓
            holdings = get_current_holdings()
            holding_codes = [h['code'] for h in holdings]
            
            # 获取监控池
            watchlist_codes = get_watchlist_codes()
            
            return FilterConfig(
                holdings=holding_codes,
                watchlist=watchlist_codes,
                sector_keywords=self._get_all_sector_keywords(),
                market_keywords=self.MARKET_KEYWORDS,
            )
        except Exception as e:
            logger.error(f"从数据库加载配置失败: {e}")
            return FilterConfig()
    
    def _get_all_sector_keywords(self) -> List[str]:
        """获取所有板块关键词"""
        keywords = []
        for kws in self.SECTOR_KEYWORDS.values():
            keywords.extend(kws)
        return keywords
    
    def _build_stock_name_map(self) -> Dict[str, str]:
        """构建股票名称映射"""
        # 合并预定义和数据库中的
        name_map = dict(self.STOCK_NAME_MAP)
        
        # 添加持仓和监控池的映射
        for code in self.config.all_stocks:
            if code not in name_map.values():
                # 尝试从数据库获取名称
                pass  # 需要额外查询
        
        return name_map
    
    def filter_news(self, news_list: List[NewsItem]) -> List[NewsItem]:
        """
        过滤新闻
        
        优先级：
        1. 持仓股相关（最高优先级）
        2. 监控池相关
        3. 热点板块相关
        4. 市场重大事件
        
        Args:
            news_list: 新闻列表
            
        Returns:
            List[NewsItem]: 过滤后的新闻
        """
        filtered = []
        
        for news in news_list:
            # 计算相关性和重要性
            relevance = self._calc_relevance(news)
            
            if relevance > 0:
                news.importance = min(news.importance + relevance, 100)
                filtered.append(news)
        
        # 按重要性排序
        filtered.sort(key=lambda x: x.importance, reverse=True)
        
        return filtered
    
    def _calc_relevance(self, news: NewsItem) -> int:
        """
        计算新闻与关注列表的相关性
        
        Returns:
            int: 相关性评分(0-100)
        """
        text = f"{news.title} {news.content}"
        score = 0
        
        # 1. 持仓股相关（最高权重）
        for code in self.config.holdings:
            if code in news.related_stocks:
                score += 50
            # 检查股票名称
            for name, mapped_code in self.stock_names.items():
                if mapped_code == code and name in text:
                    score += 40
                    # 添加到相关股票
                    if code not in news.related_stocks:
                        news.related_stocks.append(code)
        
        # 2. 监控池相关
        for code in self.config.watchlist:
            if code in news.related_stocks:
                score += 30
            for name, mapped_code in self.stock_names.items():
                if mapped_code == code and name in text:
                    score += 25
                    if code not in news.related_stocks:
                        news.related_stocks.append(code)
        
        # 3. 热点板块相关
        for sector, keywords in self.SECTOR_KEYWORDS.items():
            for kw in keywords:
                if kw in text:
                    score += 15
                    news.category = sector
                    break
        
        # 4. 市场重大事件
        for kw in self.MARKET_KEYWORDS:
            if kw in text:
                score += 20
                if not news.category:
                    news.category = "市场重大"
        
        return score
    
    def is_important(self, news: NewsItem) -> bool:
        """判断新闻是否重要"""
        return news.importance >= self.config.min_importance
    
    def get_stock_related_news(
        self,
        news_list: List[NewsItem],
        stock_code: str
    ) -> List[NewsItem]:
        """
        获取特定股票相关的新闻
        
        Args:
            news_list: 新闻列表
            stock_code: 股票代码
            
        Returns:
            List[NewsItem]: 相关新闻
        """
        related = []
        
        for news in news_list:
            if stock_code in news.related_stocks:
                related.append(news)
                continue
            
            # 检查股票名称
            text = f"{news.title} {news.content}"
            for name, code in self.stock_names.items():
                if code == stock_code and name in text:
                    related.append(news)
                    break
        
        return related


# 便捷函数
def filter_for_user(news_list: List[NewsItem]) -> List[NewsItem]:
    """
    为用户过滤新闻（使用数据库配置）
    
    Args:
        news_list: 新闻列表
        
    Returns:
        List[NewsItem]: 过滤后的新闻
    """
    filter_obj = NewsFilter()
    return filter_obj.filter_news(news_list)


def should_push(news: NewsItem, min_importance: int = 30) -> bool:
    """
    判断新闻是否应该推送
    
    Args:
        news: 新闻条目
        min_importance: 最小重要性
        
    Returns:
        bool: 是否推送
    """
    return news.importance >= min_importance


if __name__ == "__main__":
    # 测试
    from core.news_crawler.cls_crawler import CLSNewsCrawler
    
    logging.basicConfig(level=logging.INFO)
    
    # 获取新闻
    crawler = CLSNewsCrawler()
    news_list = crawler.fetch_latest(limit=20)
    
    # 过滤
    filter_obj = NewsFilter()
    filtered = filter_obj.filter_news(news_list)
    
    print(f"\n原始新闻: {len(news_list)} 条")
    print(f"过滤后: {len(filtered)} 条\n")
    
    for news in filtered[:5]:
        print(f"[{news.timestamp}] 重要性:{news.importance} {news.title}")
        print(f"  分类: {news.category} 股票: {news.related_stocks}")
        print()
