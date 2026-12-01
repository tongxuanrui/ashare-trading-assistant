"""
财联社数据清洗器 - 实际实现
"""

import logging
import re
from datetime import datetime
from typing import List

from services.news.core import BaseCleaner
from services.news.models import RawData, News, Sentiment


logger = logging.getLogger("news.cls.cleaner")


class CLSDataCleaner(BaseCleaner):
    """
    财联社数据清洗器
    
    将原始数据清洗为标准化的News对象
    """
    
    cleaner_type = "cls"
    
    # 影响力关键词
    HIGH_IMPACT_KEYWORDS = [
        '涨停', '跌停', '暴涨', '暴跌', '停牌', '复牌',
        '重大', '突发', '紧急', '重磅', '利好', '利空',
        '收购', '并购', '重组', '借壳', 'IPO', '上市',
        '政策', '监管', '证监会', '交易所',
    ]
    
    # 股票代码正则
    STOCK_CODE_PATTERN = re.compile(r'(\d{6})\.?(SH|SZ|BJ)?', re.IGNORECASE)
    
    def clean(self, raw_data: RawData) -> News:
        """
        清洗单条原始数据
        
        Args:
            raw_data: 原始数据
            
        Returns:
            清洗后的News对象
        """
        raw = raw_data.raw
        
        # 提取字段
        title = self._extract_title(raw)
        content = self._extract_content(raw)
        url = self._extract_url(raw, raw_data.url)
        publish_time = raw_data.timestamp or datetime.now()
        
        # 提取股票代码
        stock_codes = self._extract_stock_codes(title + content)
        
        # 提取标签
        tags = self._extract_tags(title + content)
        
        # 情感分析
        sentiment = self._analyze_sentiment(title + content)
        
        # 影响力评分
        impact_score = self._calculate_impact(title + content, stock_codes)
        
        # 生成唯一ID
        news_id = self._generate_id(title, publish_time)
        
        return News(
            id=news_id,
            source=raw_data.source,
            title=title,
            content=content,
            url=url,
            publish_time=publish_time,
            stock_codes=stock_codes,
            tags=tags,
            sentiment=sentiment,
            impact_score=impact_score,
            raw_data=raw,
        )
    
    def _extract_title(self, raw: dict) -> str:
        """提取标题"""
        # 尝试多个可能的字段
        for key in ['title', 'content', 'text', 'brief', 'desc']:
            if key in raw and raw[key]:
                return str(raw[key]).strip()
        return "无标题"
    
    def _extract_content(self, raw: dict) -> str:
        """提取内容"""
        # 尝试多个可能的字段
        for key in ['content', 'text', 'detail', 'body']:
            if key in raw and raw[key]:
                return str(raw[key]).strip()
        return ""
    
    def _extract_url(self, raw: dict, default_url: str) -> str:
        """提取URL"""
        for key in ['url', 'link', 'href', 'shareUrl']:
            if key in raw and raw[key]:
                return str(raw[key])
        return default_url
    
    def _extract_stock_codes(self, text: str) -> List[str]:
        """从文本中提取股票代码"""
        codes = []
        matches = self.STOCK_CODE_PATTERN.findall(text)
        for match in matches:
            code = match[0]
            if len(code) == 6 and code.isdigit():
                # 判断市场
                if code.startswith('6'):
                    codes.append(f"{code}.SH")
                elif code.startswith('0') or code.startswith('3'):
                    codes.append(f"{code}.SZ")
                elif code.startswith('8') or code.startswith('4'):
                    codes.append(f"{code}.BJ")
        return list(set(codes))  # 去重
    
    def _extract_tags(self, text: str) -> List[str]:
        """提取标签"""
        tags = []
        
        # 关键词映射
        tag_keywords = {
            '业绩': ['业绩', '净利润', '营收', '增长', '下降'],
            '并购': ['收购', '并购', '重组', '借壳'],
            '政策': ['政策', '监管', '证监会', '交易所', '国务院'],
            '增减持': ['增持', '减持', '回购'],
            '股权': ['股权', '股份', '股东', '实控人'],
            '解禁': ['解禁', '限售', '流通'],
            '分红': ['分红', '派息', '送转'],
            'IPO': ['IPO', '上市', '申购', '发行'],
        }
        
        for tag, keywords in tag_keywords.items():
            if any(kw in text for kw in keywords):
                tags.append(tag)
        
        return tags
    
    def _analyze_sentiment(self, text: str) -> Sentiment:
        """情感分析"""
        positive_words = ['利好', '增长', '上涨', '涨停', '突破', '超预期', '盈利', '增持']
        negative_words = ['利空', '下降', '下跌', '跌停', '亏损', '减持', '暴雷', '违规']
        
        pos_count = sum(1 for w in positive_words if w in text)
        neg_count = sum(1 for w in negative_words if w in text)
        
        if pos_count > neg_count:
            return Sentiment.POSITIVE
        elif neg_count > pos_count:
            return Sentiment.NEGATIVE
        else:
            return Sentiment.NEUTRAL
    
    def _calculate_impact(self, text: str, stock_codes: List[str]) -> int:
        """计算影响力评分"""
        score = 50  # 基础分
        
        # 高影响力关键词
        for keyword in self.HIGH_IMPACT_KEYWORDS:
            if keyword in text:
                score += 10
        
        # 有具体股票代码
        if stock_codes:
            score += 15
        
        # 长度因素（太短可能不重要）
        if len(text) < 20:
            score -= 10
        elif len(text) > 100:
            score += 5
        
        # 限制在0-100
        return max(0, min(100, score))
    
    def _generate_id(self, title: str, publish_time: datetime) -> str:
        """生成唯一ID"""
        import hashlib
        content = f"{title}:{publish_time.isoformat()}"
        return hashlib.md5(content.encode()).hexdigest()[:16]
