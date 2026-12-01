"""
新闻服务配置

集中管理所有配置，支持环境变量覆盖
"""

import os
from dataclasses import dataclass, field
from typing import List


@dataclass
class SourceConfig:
    """数据源配置"""
    timeout: int = 30
    max_retries: int = 3
    retry_delay: float = 2.0
    rate_limit: float = 1.0  # 最小请求间隔(秒)


@dataclass
class CleanerConfig:
    """清洗器配置"""
    # 影响力评分阈值
    min_impact_score: int = 35
    
    # 内容长度限制
    max_content_length: int = 2000
    
    # 股票代码提取开关
    extract_stock_codes: bool = True


@dataclass
class FilterConfig:
    """过滤器配置"""
    # 影响力阈值
    min_impact_score: int = 60
    
    # 监控的股票代码
    watch_stock_codes: List[str] = field(default_factory=list)
    
    # 关注的标签
    watch_tags: List[str] = field(default_factory=lambda: [
        '政策', '业绩', '并购', '增减持', '重大合同'
    ])
    
    # 去重时间窗口(分钟)
    dedup_window_minutes: int = 60


@dataclass
class SchedulerConfig:
    """调度器配置"""
    # 抓取间隔(秒)
    interval: int = 300
    
    # 单次最大抓取条数
    max_items_per_run: int = 50
    
    # 失败重试间隔(秒)
    error_retry_interval: int = 60


@dataclass
class NewsConfig:
    """新闻服务总配置"""
    source: SourceConfig = field(default_factory=SourceConfig)
    cleaner: CleanerConfig = field(default_factory=CleanerConfig)
    filter: FilterConfig = field(default_factory=FilterConfig)
    scheduler: SchedulerConfig = field(default_factory=SchedulerConfig)
    
    # 调试模式
    debug: bool = False
    
    # 日志级别
    log_level: str = "INFO"
    
    @classmethod
    def from_env(cls) -> "NewsConfig":
        """从环境变量加载配置"""
        config = cls()
        
        # Source
        if timeout := os.getenv("NEWS_SOURCE_TIMEOUT"):
            config.source.timeout = int(timeout)
        if retries := os.getenv("NEWS_SOURCE_MAX_RETRIES"):
            config.source.max_retries = int(retries)
        
        # Filter
        if min_score := os.getenv("NEWS_FILTER_MIN_SCORE"):
            config.filter.min_impact_score = int(min_score)
        
        # Scheduler
        if interval := os.getenv("NEWS_SCHEDULER_INTERVAL"):
            config.scheduler.interval = int(interval)
        
        # Global
        if debug := os.getenv("NEWS_DEBUG"):
            config.debug = debug.lower() in ('true', '1', 'yes')
        if log_level := os.getenv("NEWS_LOG_LEVEL"):
            config.log_level = log_level
        
        return config


# 全局配置实例
_config: NewsConfig = None


def get_config() -> NewsConfig:
    """获取配置（单例）"""
    global _config
    if _config is None:
        _config = NewsConfig.from_env()
    return _config


def set_config(config: NewsConfig):
    """设置配置（测试用）"""
    global _config
    _config = config
