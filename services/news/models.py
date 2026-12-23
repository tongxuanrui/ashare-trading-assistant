"""
数据模型 - Pydantic 定义

所有数据模型集中定义，避免循环导入
"""

from datetime import datetime
from enum import Enum
from typing import List, Dict, Any, Optional

try:
    import pydantic
except ModuleNotFoundError as exc:
    if exc.name != "pydantic":
        raise
    raise ModuleNotFoundError(
        "新闻扩展需要 Pydantic 2，请运行 python -m pip install -r requirements-news.txt",
        name="pydantic",
    ) from exc
if not pydantic.__version__.startswith("2."):
    raise ImportError("新闻扩展需要 Pydantic 2，请检查 requirements-news.txt")
from pydantic import BaseModel, ConfigDict, Field


class Sentiment(str, Enum):
    """情感类型"""
    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"


class NewsTag(str, Enum):
    """新闻标签"""
    POLICY = "政策"
    PERFORMANCE = "业绩"
    MERGER = "并购"
    HOLDING_CHANGE = "增减持"
    MAJOR_CONTRACT = "重大合同"
    AI = "AI"
    ROBOT = "机器人"
    NEW_ENERGY = "新能源"
    SOLID_BATTERY = "固态电池"
    CHIP = "芯片"
    AUTOMOTIVE = "汽车"
    MEDICINE = "医药"


class RawData(BaseModel):
    """
    原始数据模型
    
    数据源返回的原始格式，未经过任何处理
    """
    source: str = Field(..., description="数据来源标识")
    raw: Dict[str, Any] = Field(..., description="原始数据内容")
    url: str = Field("", description="数据来源URL")
    status_code: int = Field(200, description="HTTP状态码")
    fetch_time: datetime = Field(default_factory=datetime.now, description="获取时间")
    error: Optional[str] = Field(None, description="错误信息")
    
    model_config = ConfigDict(arbitrary_types_allowed=True)


class News(BaseModel):
    """
    标准化新闻模型（原 CrawlerResult）
    
    经过清洗后的标准格式
    """
    # 唯一标识
    id: str = Field(..., description="唯一ID (MD5)")
    
    # 来源信息
    source: str = Field(..., description="数据来源")
    
    # 内容
    title: str = Field(..., description="标题")
    content: str = Field(..., description="正文")
    url: str = Field("", description="原文链接")
    
    # 时间
    publish_time: Optional[datetime] = Field(None, description="发布时间")
    crawl_time: datetime = Field(default_factory=datetime.now, description="抓取时间")
    
    # 关联
    stock_codes: List[str] = Field(default_factory=list, description="关联股票代码")
    tags: List[str] = Field(default_factory=list, description="分类标签")
    
    # 分析
    sentiment: Sentiment = Field(Sentiment.NEUTRAL, description="情感分析")
    impact_score: int = Field(50, ge=0, le=100, description="影响力评分")
    
    # 原始数据（调试用）
    raw_data: Optional[Dict[str, Any]] = Field(None, exclude=True)
    
    def to_push_text(self) -> str:
        """转换为推送文本"""
        lines = [
            f"📰 {self.title}",
            f"来源: {self.source}",
        ]
        if self.stock_codes:
            lines.append(f"股票: {', '.join(self.stock_codes)}")
        if self.tags:
            lines.append(f"标签: {', '.join(self.tags)}")
        lines.append(f"影响力: {self.impact_score}/100")
        return "\n".join(lines)


class FetchMetrics(BaseModel):
    """抓取指标"""
    source: str
    start_time: datetime
    end_time: Optional[datetime] = None
    raw_count: int = 0
    success_count: int = 0
    error_count: int = 0
    error_message: Optional[str] = None
    
    @property
    def duration_ms(self) -> int:
        if self.end_time:
            return int((self.end_time - self.start_time).total_seconds() * 1000)
        return 0
    
    @property
    def success_rate(self) -> float:
        total = self.success_count + self.error_count
        if total == 0:
            return 0.0
        return self.success_count / total


# 兼容旧名称
CrawlerResult = News

# 兼容RawNews（用于旧爬虫）
RawNews = News
