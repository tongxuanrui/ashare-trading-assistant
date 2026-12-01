"""
财联社数据清洗器

将财联社原始数据转换为标准格式
"""

from typing import List, Optional
import logging

from services.news.core.base_cleaner import BaseCleaner, RawData
from services.news.models import News

logger = logging.getLogger(__name__)


class CLSDataCleaner(BaseCleaner):
    """
    财联社数据清洗器
    """
    
    source = "cls"
    
    def _parse_raw(self, raw_data: RawData) -> Optional:
        """解析单条原始数据"""
        raw = raw_data.raw
        
        # 如果是HTML包装，提取内容
        if 'html' in raw:
            return None  # HTML需要额外解析，暂不处理
        
        # 提取字段
        content = self._extract_content(raw)
        if not content:
            return None
        
        title = content[:80] + ('...' if len(content) > 80 else '')
        
        # 提取时间
        time_str = raw.get('time', raw.get('ctime', raw.get('publish_time', '')))
        publish_time = self.parse_time(time_str)
        
        # 提取股票代码
        stock_codes = self._extract_stock_codes(raw, content)
        
        # 提取URL
        url = raw.get('url', raw.get('share_url', ''))
        if url and not url.startswith('http'):
            url = f"https://www.cls.cn{url}"
        
        # 分类标签
        tags = self.classify_tags(title, content)
        
        # 情感分析
        sentiment = self.analyze_sentiment(title, content)
        
        # 创建结果
        result = News(
            source=self.source,
            title=title,
            content=content,
            url=url,
            publish_time=publish_time,
            stock_codes=stock_codes,
            tags=tags,
            sentiment=sentiment,
            impact_score=0,  # 后面计算
            raw_data=raw,
        )
        
        # 计算影响力
        result.impact_score = self.calculate_impact(
            title, content, tags, stock_codes
        )
        
        return result
    
    def _extract_content(self, raw: dict) -> str:
        """提取内容文本"""
        # 尝试不同字段名
        for key in ['content', 'text', 'title', 'body', 'desc', 'description']:
            if key in raw and raw[key]:
                content = str(raw[key]).strip()
                if content:
                    return content
        return ""
    
    def _extract_stock_codes(self, raw: dict, content: str) -> List[str]:
        """提取股票代码"""
        codes = []
        
        # 从stocks字段提取
        if 'stocks' in raw and isinstance(raw['stocks'], list):
            for s in raw['stocks']:
                if isinstance(s, dict):
                    code = s.get('code', s.get('symbol', s.get('stock_code', '')))
                    if code:
                        codes.append(self._normalize_code(code))
        
        # 从content提取
        content_codes = self.extract_stock_codes(content)
        codes.extend(content_codes)
        
        return list(set(codes))
    
    def _normalize_code(self, code: str) -> str:
        """标准化股票代码"""
        code = str(code).strip()
        
        # 已有后缀
        if '.' in code:
            parts = code.split('.')
            return f"{parts[0]}.{parts[1].upper()}"
        
        # 纯数字，判断市场
        if len(code) == 6 and code.isdigit():
            if code.startswith('6'):
                return f"{code}.SH"
            else:
                return f"{code}.SZ"
        
        return code
