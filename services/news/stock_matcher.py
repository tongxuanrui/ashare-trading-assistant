"""
股票池关联模块

关联新闻与监控股票池
"""

import logging
import re
from typing import List, Set

from services.news.models import News

# 导入数据库
import sys
sys.path.insert(0, '.')
from core.database import get_watchlist_codes, get_current_holdings


logger = logging.getLogger("news.stock_matcher")


class StockPoolMatcher:
    """
    股票池匹配器
    
    将新闻与股票池关联
    """
    
    def __init__(self):
        self.logger = logging.getLogger("news.stock_matcher")
        # 股票代码到名称的映射
        self._stock_map = {}
        # 股票名称到代码的映射
        self._name_map = {}
        self._load_stock_pool()
    
    def _load_stock_pool(self):
        """加载股票池"""
        try:
            # 从数据库加载监控池
            watchlist = get_watchlist_codes()
            holdings = get_current_holdings()
            
            # 合并股票池（去重）
            all_codes = set(watchlist + list(holdings.keys()))
            
            self.logger.info(f"加载股票池: {len(all_codes)} 只")
            
            # 这里简化处理，实际需要查询股票名称
            # 从数据库获取股票基本信息
            from core.database import get_conn
            with get_conn() as conn:
                for code in all_codes:
                    row = conn.execute(
                        "SELECT name FROM stock_basic WHERE ts_code = ?",
                        (code,)
                    ).fetchone()
                    if row:
                        name = row['name']
                        self._stock_map[code] = name
                        self._name_map[name] = code
                    else:
                        # 如果没有基本信息，使用代码作为名称
                        self._stock_map[code] = code
                        self._name_map[code] = code
                        
        except Exception as e:
            self.logger.error(f"加载股票池失败: {e}")
    
    def match_news(self, news: News) -> List[str]:
        """
        匹配新闻关联的股票
        
        Args:
            news: 新闻对象
            
        Returns:
            关联的股票代码列表
        """
        matched = set()
        
        # 1. 检查新闻中已有的股票代码
        if news.stock_codes:
            for code in news.stock_codes:
                if code in self._stock_map:
                    matched.add(code)
        
        # 2. 从标题和内容中提取股票名称/代码
        text = f"{news.title} {news.content}"
        
        # 匹配股票代码 (如 600010.SH, 002261.SZ)
        code_pattern = r'(\d{6})\.(SH|SZ|BJ)'
        for match in re.finditer(code_pattern, text, re.IGNORECASE):
            code = f"{match.group(1)}.{match.group(2).upper()}"
            if code in self._stock_map:
                matched.add(code)
        
        # 匹配股票名称
        for name, code in self._name_map.items():
            if name in text and len(name) > 2:  # 避免匹配短名称
                matched.add(code)
        
        return list(matched)
    
    def is_related(self, news: News) -> bool:
        """判断新闻是否与股票池相关"""
        return len(self.match_news(news)) > 0
    
    def get_pool_codes(self) -> Set[str]:
        """获取股票池代码"""
        return set(self._stock_map.keys())
    
    def get_pool_names(self) -> Set[str]:
        """获取股票池名称"""
        return set(self._name_map.keys())


# 全局匹配器实例
_matcher = None


def get_matcher() -> StockPoolMatcher:
    """获取全局匹配器实例"""
    global _matcher
    if _matcher is None:
        _matcher = StockPoolMatcher()
    return _matcher
