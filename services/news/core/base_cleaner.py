"""
清洗器基类

实现 ICleaner 接口，提供通用清洗工具
"""

import re
import hashlib
import logging
from typing import List, Optional, Dict, Any
from datetime import datetime

from services.news.interfaces import ICleaner
from services.news.models import RawData, News, Sentiment
from services.news.config import get_config


class BaseCleaner(ICleaner):
    """
    数据清洗抽象基类
    
    提供：
    - 批量清洗
    - 单条清洗
    - 通用工具方法
    """
    
    source: str = ""
    
    def __init__(self):
        self.logger = logging.getLogger(f"news.cleaner.{self.source}")
        self.config = get_config().cleaner
    
    def clean(self, raw_data_list: List[RawData]) -> List[News]:
        """
        批量清洗原始数据
        
        过滤掉：
        - 有error标记的
        - 清洗失败的
        - 不符合质量要求的
        """
        results = []
        
        for raw in raw_data_list:
            # 跳过错误数据
            if raw.error:
                self.logger.debug(f"跳过错误数据: {raw.error}")
                continue
            
            # 跳过其他来源的数据
            if raw.source != self.source:
                self.logger.debug(f"跳过其他来源: {raw.source}")
                continue
            
            try:
                news = self.clean_single(raw)
                if news and self._validate(news):
                    results.append(news)
            except Exception as e:
                self.logger.warning(f"清洗失败: {e}")
                continue
        
        return results
    
    def clean_single(self, raw_data: RawData) -> Optional[News]:
        """清洗单条数据"""
        try:
            return self._parse_raw(raw_data)
        except Exception as e:
            self.logger.warning(f"解析失败: {e}")
            return None
    
    def _validate(self, news: News) -> bool:
        """
        验证新闻质量
        
        子类可覆盖添加更多验证
        """
        # 必须有标题
        if not news.title or len(news.title) < 5:
            return False
        
        # 内容长度检查
        if len(news.content) > self.config.max_content_length:
            news.content = news.content[:self.config.max_content_length] + "..."
        
        # 影响力检查
        if news.impact_score < self.config.min_impact_score:
            self.logger.debug(f"影响力不足: {news.impact_score}")
            return False
        
        return True
    
    # ============ 通用工具方法 ============
    
    def extract_stock_codes(self, text: str) -> List[str]:
        """从文本中提取股票代码"""
        if not self.config.extract_stock_codes:
            return []
        
        codes = []
        text = str(text)
        
        # 匹配 6位数字 + .SH/.SZ
        pattern1 = r'(\d{6})\.(SH|SZ)'
        matches = re.findall(pattern1, text.upper())
        codes.extend([f"{m[0]}.{m[1]}" for m in matches])
        
        # 匹配 括号内的6位数字
        pattern2 = r'\((\d{6})\)'
        matches = re.findall(pattern2, text)
        for m in matches:
            market = 'SH' if m.startswith('6') else 'SZ'
            codes.append(f"{m}.{market}")
        
        # 匹配 纯6位数字
        pattern3 = r'(?<![\d\w.])([036]\d{5})(?![\d\w.])'
        matches = re.findall(pattern3, text)
        for m in matches:
            if m.startswith('6'):
                codes.append(f"{m}.SH")
            else:
                codes.append(f"{m}.SZ")
        
        return list(set(codes))
    
    def classify_tags(self, title: str, content: str = "") -> List[str]:
        """新闻分类标签"""
        text = (title + " " + content).lower()
        tags = []
        
        # 定义标签关键词
        tag_keywords = {
            '政策': ['政策', '监管', '证监会', '央行', '国务院', '发改委', '银保监会'],
            '业绩': ['业绩', '财报', '年报', '季报', '净利润', '营收', '预增', '预亏', '扭亏'],
            '并购': ['收购', '并购', '重组', '借壳', '资产注入', '股权转让'],
            '增减持': ['增持', '减持', '回购', '股权激励', '员工持股'],
            '重大合同': ['合同', '订单', '中标', '框架协议', '战略合作协议'],
            'AI': ['人工智能', 'ai', '大模型', 'chatgpt', '算力', '算法'],
            '机器人': ['机器人', '人形机器人', '减速器', '伺服电机'],
            '新能源': ['新能源', '光伏', '储能', '锂电', '锂电池'],
            '固态电池': ['固态电池', '半固态', '凝聚态电池'],
            '芯片': ['芯片', '半导体', '光刻机', '光刻胶', '国产替代'],
            '汽车': ['汽车', '新能源车', '比亚迪', '特斯拉'],
            '医药': ['医药', '创新药', 'cxo', '医疗器械', '中药'],
        }
        
        for tag, keywords in tag_keywords.items():
            if any(k in text for k in keywords):
                tags.append(tag)
        
        return tags
    
    def analyze_sentiment(self, title: str, content: str = "") -> Sentiment:
        """简单情感分析"""
        text = title + " " + content
        
        positive_words = ['利好', '大涨', '涨停', '突破', '创新高', '预增', '中标', '获批', '签署', '合作']
        negative_words = ['利空', '大跌', '跌停', '破发', '预亏', '减持', '违规', '调查', '退市', '处罚']
        
        pos_count = sum(1 for w in positive_words if w in text)
        neg_count = sum(1 for w in negative_words if w in text)
        
        if pos_count > neg_count:
            return Sentiment.POSITIVE
        elif neg_count > pos_count:
            return Sentiment.NEGATIVE
        return Sentiment.NEUTRAL
    
    def parse_time(self, time_str: str) -> Optional[datetime]:
        """解析时间字符串"""
        if not time_str:
            return None
        
        formats = [
            '%Y-%m-%d %H:%M:%S',
            '%Y-%m-%d %H:%M',
            '%Y/%m/%d %H:%M:%S',
            '%Y/%m/%d %H:%M',
            '%H:%M:%S',
            '%H:%M',
        ]
        
        for fmt in formats:
            try:
                return datetime.strptime(time_str.strip(), fmt)
            except ValueError:
                continue
        
        # 尝试时间戳
        try:
            timestamp = int(time_str)
            if timestamp > 1e12:
                timestamp = timestamp / 1000
            return datetime.fromtimestamp(timestamp)
        except:
            pass
        
        return None
    
    def calculate_impact(self, title: str, content: str, 
                        tags: List[str], stock_codes: List[str]) -> int:
        """计算影响力评分"""
        score = 50
        text = title + " " + content
        
        # 政策类加分
        if '政策' in tags:
            score += 20
        
        # 业绩/并购类加分
        if any(t in tags for t in ['业绩', '并购']):
            score += 15
        
        # 增减持加分
        if '增减持' in tags:
            score += 10
        
        # 负面情感加分
        if self.analyze_sentiment(title, content) == Sentiment.NEGATIVE:
            score += 10
        
        # 涉及具体股票加分
        if stock_codes:
            score += 15
        
        # 紧急关键词
        urgent_keywords = ['突发', '紧急', '重磅', '重大', '刚刚']
        if any(k in text for k in urgent_keywords):
            score += 10
        
        return min(100, max(0, score))
    
    def generate_id(self, source: str, title: str) -> str:
        """生成唯一ID"""
        content = f"{source}:{title}"
        return hashlib.md5(content.encode()).hexdigest()[:12]
