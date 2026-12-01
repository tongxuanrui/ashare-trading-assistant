"""
数据清洗器基类

职责：将原始数据转换为标准化的 CrawlerResult
"""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import List, Dict, Any, Optional
import logging
import hashlib
import re

from services.news.sources.base import RawData

# 延迟导入避免循环依赖
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from services.news.models import News

logger = logging.getLogger(__name__)


class DataCleaner(ABC):
    """
    数据清洗器基类
    
    子类必须实现：
    - clean(raw_data_list: List[RawData]) -> List[CrawlerResult]
    """
    
    source: str = ""  # 对应的数据源标识
    
    def __init__(self):
        self.logger = logging.getLogger(f"{__name__}.{self.source}")
    
    @abstractmethod
    def clean(self, raw_data_list: List[RawData]) -> List:
        """
        清洗原始数据
        
        Args:
            raw_data_list: 原始数据列表
            
        Returns:
            List: 标准化结果 (News 对象列表)
        """
        pass
    
    def clean_single(self, raw_data: RawData) -> Optional:
        """清洗单条数据"""
        if raw_data.error:
            return None
        
        try:
            return self._parse_raw(raw_data)
        except Exception as e:
            self.logger.warning(f"解析失败: {e}")
            return None
    
    @abstractmethod
    def _parse_raw(self, raw_data: RawData) -> Optional:
        """解析单条原始数据 - 子类实现"""
        pass
    
    # ============ 通用工具方法 ============
    
    def extract_stock_codes(self, text: str) -> List[str]:
        """从文本中提取股票代码"""
        codes = []
        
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
        
        # 匹配 纯6位数字（根据首位判断市场）
        pattern3 = r'(?<![\d\w])([036]\d{5})(?![\d\w])'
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
        
        # 政策类
        policy_keywords = ['政策', '监管', '证监会', '央行', '国务院', '发改委', '银保监会']
        if any(k in text for k in policy_keywords):
            tags.append('政策')
        
        # 业绩类
        performance_keywords = ['业绩', '财报', '年报', '季报', '净利润', '营收', '预增', '预亏', '扭亏']
        if any(k in text for k in performance_keywords):
            tags.append('业绩')
        
        # 并购类
        merge_keywords = ['收购', '并购', '重组', '借壳', '资产注入', '股权转让']
        if any(k in text for k in merge_keywords):
            tags.append('并购')
        
        # 增减持
        holding_keywords = ['增持', '减持', '回购', '股权激励', '员工持股']
        if any(k in text for k in holding_keywords):
            tags.append('增减持')
        
        # 重大合同
        contract_keywords = ['合同', '订单', '中标', '框架协议', '战略合作协议']
        if any(k in text for k in contract_keywords):
            tags.append('重大合同')
        
        # 热点概念
        hot_concepts = {
            'AI': ['人工智能', 'ai', '大模型', 'chatgpt', '算力', '算法'],
            '机器人': ['机器人', '人形机器人', '减速器', '伺服电机'],
            '新能源': ['新能源', '光伏', '储能', '锂电', '锂电池', '宁德时代'],
            '固态电池': ['固态电池', '半固态', '凝聚态电池'],
            '芯片': ['芯片', '半导体', '光刻机', '光刻胶', '国产替代', '先进封装'],
            '汽车': ['汽车', '新能源车', '比亚迪', '特斯拉', '造车新势力'],
            '医药': ['医药', '创新药', 'cxo', '医疗器械', '中药'],
        }
        for concept, keywords in hot_concepts.items():
            if any(k in text for k in keywords):
                tags.append(concept)
        
        return tags
    
    def analyze_sentiment(self, title: str, content: str = "") -> str:
        """简单情感分析"""
        text = title + " " + content
        
        positive_words = ['利好', '大涨', '涨停', '突破', '创新高', '预增', '中标', '获批', '签署', '合作']
        negative_words = ['利空', '大跌', '跌停', '破发', '预亏', '减持', '违规', '调查', '退市', '处罚', '亏损']
        
        pos_count = sum(1 for w in positive_words if w in text)
        neg_count = sum(1 for w in negative_words if w in text)
        
        if pos_count > neg_count:
            return 'positive'
        elif neg_count > pos_count:
            return 'negative'
        return 'neutral'
    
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
            if timestamp > 1e12:  # 毫秒
                timestamp = timestamp / 1000
            return datetime.fromtimestamp(timestamp)
        except:
            pass
        
        return None
    
    def calculate_impact(self, title: str, content: str, tags: List[str], 
                        stock_codes: List[str]) -> int:
        """计算影响力评分"""
        score = 50  # 基础分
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
        
        # 负面情感加分（更需要关注）
        if self.analyze_sentiment(title, content) == 'negative':
            score += 10
        
        # 涉及具体股票加分
        if stock_codes:
            score += 15
        
        # 标题关键词
        urgent_keywords = ['突发', '紧急', '重磅', '重大', '刚刚']
        if any(k in text for k in urgent_keywords):
            score += 10
        
        return min(100, max(0, score))
    
    def generate_id(self, source: str, title: str) -> str:
        """生成唯一ID"""
        content = f"{source}:{title}"
        return hashlib.md5(content.encode()).hexdigest()[:12]


# 延迟导入避免循环依赖 - 使用类型注释字符串
# News 类在运行时从 services.news.models 导入
