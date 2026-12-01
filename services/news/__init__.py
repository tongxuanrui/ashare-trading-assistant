"""
新闻服务模块 v2.0

改进后的架构，解决以下问题：
1. 循环导入 → 提取共享模型到 models.py
2. 缺乏数据验证 → 使用 Pydantic 模型
3. Source/Cleaner 隐式耦合 → 显式注册表 + 工厂模式
4. 错误处理不统一 → 定义异常体系
5. 配置分散 → 集中配置 + 环境变量
6. 缺少监控 → 指标收集器
7. 存储层缺失 → Repository 模式

架构：
- config.py      : 集中配置
- models.py      : Pydantic 数据模型
- exceptions.py  : 异常体系
- interfaces.py  : 抽象接口
- registry.py    : 统一注册表
- metrics.py     : 指标收集
- core/          : 抽象基类
- impl/          : 具体实现
- services/      : 业务服务

使用示例：
    from services.news import CrawlerService, SchedulerService
    
    # 方式1：使用服务
    service = CrawlerService(crawler_sources=['cls'])
    news = service.fetch_and_filter()
    
    # 方式2：使用调度器
    scheduler = SchedulerService()
    scheduler.on_tick = lambda news: print(f"收到 {len(news)} 条")
    scheduler.start()
"""

# 配置
from services.news.config import get_config, NewsConfig

# 模型
from services.news.models import (
    RawData,
    News,
    CrawlerResult,  # 兼容旧名
    FetchMetrics,
    Sentiment,
)

# 异常
from services.news.exceptions import (
    NewsException,
    FetchException,
    ParseException,
    ValidationException,
)

# 接口
from services.news.interfaces import (
    ISource,
    ICleaner,
    IFilter,
    IRepository,
    ICrawler,
)

# 注册表
from services.news.registry import (
    SourceRegistry,
    CleanerRegistry,
    CrawlerRegistry,
    FilterRegistry,
    RepositoryRegistry,
    register_source,
    register_cleaner,
    register_crawler,
    create_source,
    create_cleaner,
    create_crawler,
)

# 核心基类
from services.news.core import (
    BaseSource,
    BaseCleaner,
    BaseCrawler,
)

# 指标
from services.news.metrics import (
    MetricsCollector,
    get_metrics_collector,
)

# 服务
from services.news.services import (
    CrawlerService,
    SchedulerService,
    PushService,
    start_news_scheduler,
    create_feishu_pusher,
)

# 具体实现（自动注册）
from services.news.impl import (
    CaiLianSheSource,
    CLSDataCleaner,
    CaiLianSheCrawler,
    DefaultNewsFilter,
    MemoryRepository,
)

__all__ = [
    # 配置
    'get_config',
    'NewsConfig',
    
    # 模型
    'RawData',
    'News',
    'CrawlerResult',
    'FetchMetrics',
    'Sentiment',
    
    # 异常
    'NewsException',
    'FetchException',
    'ParseException',
    'ValidationException',
    
    # 接口
    'ISource',
    'ICleaner',
    'IFilter',
    'IRepository',
    'ICrawler',
    
    # 注册表
    'SourceRegistry',
    'CleanerRegistry',
    'CrawlerRegistry',
    'FilterRegistry',
    'RepositoryRegistry',
    'register_source',
    'register_cleaner',
    'register_crawler',
    'create_source',
    'create_cleaner',
    'create_crawler',
    
    # 核心基类
    'BaseSource',
    'BaseCleaner',
    'BaseCrawler',
    
    # 指标
    'MetricsCollector',
    'get_metrics_collector',
    
    # 服务
    'CrawlerService',
    'SchedulerService',
    'PushService',
    'start_news_scheduler',
    'create_feishu_pusher',
    
    # 实现
    'CaiLianSheSource',
    'CLSDataCleaner',
    'CaiLianSheCrawler',
    'DefaultNewsFilter',
    'MemoryRepository',
]

__version__ = "2.0.0"
