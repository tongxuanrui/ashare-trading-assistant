#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
实时财经新闻 API 接入模块

使用 realtime-news.top API 获取实时快讯
"""

import os
import sys
import json
import logging
import hashlib
import time
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from dataclasses import dataclass, asdict
from enum import Enum

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# 阶段3：使用存储抽象层，保持向后兼容
from services.news.news_storage_backend import get_storage, save_news_batch, get_recent_news

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class CircuitState(Enum):
    """熔断器状态"""
    CLOSED = "closed"      # 正常状态
    OPEN = "open"          # 熔断状态
    HALF_OPEN = "half_open"  # 半开状态


class CircuitBreaker:
    """
    熔断器 - 防止API故障级联
    
    重构版本特性：
    - 失败阈值触发熔断
    - 超时后自动恢复
    - 半开状态试探性恢复
    """
    
    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_timeout: int = 60,
        half_open_max_calls: int = 3
    ):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_max_calls = half_open_max_calls
        
        self.state = CircuitState.CLOSED
        self.failure_count = 0
        self.last_failure_time = None
        self.half_open_calls = 0
        self._lock = None  # 简单实现，生产环境用 threading.Lock
        
    def call(self, func, *args, **kwargs):
        """执行受保护的函数"""
        if self.state == CircuitState.OPEN:
            if self._should_attempt_reset():
                self.state = CircuitState.HALF_OPEN
                self.half_open_calls = 0
                logger.info("熔断器进入半开状态，尝试恢复")
            else:
                raise CircuitBreakerOpenError("熔断器开启，服务暂时不可用")
        
        try:
            result = func(*args, **kwargs)
            self._on_success()
            return result
        except Exception as e:
            self._on_failure()
            raise
    
    def _should_attempt_reset(self) -> bool:
        """检查是否应该尝试重置"""
        if self.last_failure_time is None:
            return True
        return (time.time() - self.last_failure_time) >= self.recovery_timeout
    
    def _on_success(self):
        """成功处理"""
        if self.state == CircuitState.HALF_OPEN:
            self.half_open_calls += 1
            if self.half_open_calls >= self.half_open_max_calls:
                self.state = CircuitState.CLOSED
                self.failure_count = 0
                self.half_open_calls = 0
                logger.info("熔断器关闭，服务恢复正常")
        else:
            self.failure_count = 0
    
    def _on_failure(self):
        """失败处理"""
        self.failure_count += 1
        self.last_failure_time = time.time()
        
        if self.state == CircuitState.HALF_OPEN:
            self.state = CircuitState.OPEN
            logger.warning(f"熔断器开启（半开状态失败），将在{self.recovery_timeout}秒后尝试恢复")
        elif self.failure_count >= self.failure_threshold:
            self.state = CircuitState.OPEN
            logger.warning(f"熔断器开启（失败{self.failure_count}次），将在{self.recovery_timeout}秒后尝试恢复")


class CircuitBreakerOpenError(Exception):
    """熔断器开启异常"""
    pass

# API 配置 - 硬编码配置，支持环境变量覆盖
# 配置规范: https://github.com/openclaw/openclaw/blob/main/docs/data_source_config.md
DEFAULT_API_KEY = ''
DEFAULT_API_URL = 'https://realtime-news.top/api/quant/news'

def _get_api_config():
    """获取API配置（硬编码优先，环境变量可覆盖）"""
    # 优先从环境变量读取
    api_key = os.getenv('REALTIME_NEWS_API_KEY', DEFAULT_API_KEY)
    api_url = os.getenv('REALTIME_NEWS_API_URL', DEFAULT_API_URL)
    
    # 如果环境变量为空，使用硬编码默认值
    if not api_key:
        api_key = DEFAULT_API_KEY
    
    return api_key, api_url

# 延迟加载配置（避免模块导入时数据库未初始化）
API_KEY = None
API_BASE_URL = None

def _ensure_config():
    """确保配置已加载"""
    global API_KEY, API_BASE_URL
    if API_KEY is None:
        API_KEY, API_BASE_URL = _get_api_config()
    return API_KEY, API_BASE_URL


@dataclass
class NewsItem:
    """新闻条目"""
    id: str
    title: str
    content: str
    publish_time: str
    source: str
    url: str = ""
    is_important: int = 0
    sentiment: str = "neutral"
    related_stocks: List[str] = None
    keywords: List[str] = None
    impact_score: int = 0  # 影响力分数，从API获取
    
    def __post_init__(self):
        if self.related_stocks is None:
            self.related_stocks = []
        if self.keywords is None:
            self.keywords = []


class RealtimeNewsAPI:
    """
    实时新闻 API 客户端
    
    重构版本特性：
    - 熔断器保护（防止API故障级联）
    - 自适应窗口（根据数据量动态调整）
    - 指数退避重试
    """
    
    def __init__(self, api_key: str = None):
        # 确保配置已加载
        global_api_key, _ = _ensure_config()
        self.api_key = api_key or global_api_key
        self._state_file = os.path.join(os.path.dirname(__file__), '.news_fetch_state.json')
        
        # 初始化存储抽象层
        from core.state_storage import get_state_storage
        self._storage = get_state_storage()
        
        self.last_fetch_time = self._get_last_fetch_time()
        
        # 熔断器保护 - 重构版本特性
        self.circuit_breaker = CircuitBreaker(
            failure_threshold=5,
            recovery_timeout=60,
            half_open_max_calls=3
        )
        
        # 自适应窗口配置 - 重构版本特性
        self.window_config = {
            'default_hours': 1,
            'min_hours': 0.25,  # 15分钟
            'max_hours': 2,
            'target_count': 200,  # 目标数据量
            'max_count': 450,     # 触发拆分阈值
        }
        
    def _get_last_fetch_time(self) -> Optional[str]:
        """获取上次获取的最后一条新闻时间"""
        # 阶段3：使用存储抽象层
        return self._storage.get_state('realtime_news', 'last_fetch_time')
    
    def _save_last_fetch_time(self, fetch_time: str):
        """保存最后获取的新闻时间"""
        # 阶段3：使用存储抽象层
        self._storage.save_state('realtime_news', 'last_fetch_time', fetch_time)
        logger.info(f"保存最后获取时间: {fetch_time}")
    
    def _validate_year(self, date_str: str) -> bool:
        """
        P0级检查：验证日期字符串中的年份是否为当前年份或合理年份
        防止年份错误导致获取错误数据 - 这是主人的红线要求
        """
        current_year = datetime.now().year  # 2026
        
        if not date_str:
            return True
        
        try:
            year = int(date_str[:4])
            
            # 检查年份是否合理（当前年或去年）
            if year < current_year - 1:
                logger.error(f"[P0错误] 年份{year}太早！当前是{current_year}年，禁止获取旧数据")
                return False
            if year > current_year:
                logger.error(f"[P0错误] 年份{year}是未来！当前是{current_year}年")
                return False
            
            logger.debug(f"年份验证通过: {year}")
            return True
        except Exception as e:
            logger.error(f"年份验证失败: {e}")
            return False
        
    def fetch_news(self, limit: int = 500, hours_back: int = 1) -> List[NewsItem]:
        """
        获取实时新闻（基于hours_back，带递归分批查询）
        
        P0级规则：
        1. 年份验证 - 每次涉及日期/年份时必须执行
        2. 分批查询 - API单次上限500条，超过则自动拆分
        
        分批逻辑：
        - 返回数据 >= 500条 → 折半时间范围递归查询
        - 最小时间间隔：15分钟
        
        Args:
            limit: 返回条数，最大500
            hours_back: 只返回几小时内的数据
            
        Returns:
            List[NewsItem]: 新闻列表
        """
        return self._fetch_recursive(hours_back, limit)
    
    def _fetch_recursive(self, hours_back: float, limit: int, min_hours: float = 0.25) -> List[NewsItem]:
        """
        递归分批获取新闻
        
        Args:
            hours_back: 查询时间范围（小时）
            limit: 限制条数
            min_hours: 最小时间间隔（默认15分钟=0.25小时）
            
        Returns:
            List[NewsItem]: 合并后的新闻列表
        """
        try:
            import requests
            
            # 计算开始时间
            start_time = (datetime.now() - timedelta(hours=hours_back)).strftime('%Y-%m-%d %H:%M:%S')
            
            # P0级验证：检查年份
            if not self._validate_year(start_time):
                raise ValueError(f"[P0错误] start_date年份错误: {start_time}")
            
            params = {
                'api_key': self.api_key,
                'limit': min(limit, 500),
                'start_date': start_time
            }
            
            logger.info(f"[递归获取] 窗口={hours_back}h, limit={limit}, start={start_time}")
            
            items = self._do_fetch(params)
            
            # 检查是否需要分批
            if len(items) >= 500 and hours_back > min_hours:
                # 数据量达到上限，需要分批
                new_hours = hours_back / 2
                if new_hours >= min_hours:
                    logger.info(f"[分批查询] 获取{len(items)}条>=500，拆分为{new_hours}h递归查询")
                    # 先获取前半段
                    first_half = self._fetch_recursive(new_hours, limit, min_hours)
                    # 再获取后半段
                    second_half = self._fetch_recursive(new_hours, limit, min_hours)
                    # 合并去重
                    all_items = first_half + second_half
                    # 按ID去重
                    seen_ids = set()
                    unique_items = []
                    for item in all_items:
                        if item.id not in seen_ids:
                            seen_ids.add(item.id)
                            unique_items.append(item)
                    logger.info(f"[分批合并] 去重前{len(all_items)}条，去重后{len(unique_items)}条")
                    return unique_items
            
            return items
            
        except Exception as e:
            logger.exception(f"递归获取失败: {e}")
            return []
    
    def fetch_incremental(self, limit: int = 500, adaptive: bool = True) -> List[NewsItem]:
        """
        增量获取新闻 - 基于上次获取的最后一条时间
        
        重构版本特性：
        - 自适应窗口（根据数据量动态调整）
        - 熔断器保护
        - 指数退避重试
        
        Args:
            limit: 返回条数，最大500
            adaptive: 是否使用自适应窗口
            
        Returns:
            List[NewsItem]: 新闻列表
        """
        try:
            import requests
            
            # 获取上次最后获取的时间
            last_time = self._get_last_fetch_time()
            
            if last_time:
                # P0级验证：检查年份
                if not self._validate_year(last_time):
                    raise ValueError(f"[P0错误] last_fetch_time年份错误: {last_time}")
                
                # 重构版本：自适应窗口
                if adaptive:
                    # 从状态文件读取当前窗口大小
                    current_window = self._get_current_window_hours()
                    start_time = (datetime.now() - timedelta(hours=current_window)).strftime('%Y-%m-%d %H:%M:%S')
                    logger.info(f"[增量获取-自适应] 窗口={current_window}h, 开始时间={start_time}")
                else:
                    # 使用上次最后一条的时间作为本次开始时间
                    start_time = last_time
                    logger.info(f"[增量获取] 基于上次时间: {start_time}")
            else:
                # 首次获取，使用默认窗口
                default_window = self.window_config['default_hours']
                start_time = (datetime.now() - timedelta(hours=default_window)).strftime('%Y-%m-%d %H:%M:%S')
                logger.info(f"[首次获取] 无历史记录，使用默认窗口{default_window}h: {start_time}")
            
            params = {
                'api_key': self.api_key,
                'limit': min(limit, 500),
                'start_date': start_time
            }
            
            items = self._do_fetch(params)
            
            # 重构版本：自适应窗口调整
            if adaptive and items:
                current_window = self._get_current_window_hours()
                new_window = self._calculate_next_window(current_window, len(items))
                self._save_current_window_hours(new_window)
            
            # 保存最后一条新闻的时间（如果有数据）
            if items:
                # 按时间排序，取最新的
                sorted_items = sorted(items, key=lambda x: x.publish_time, reverse=True)
                latest_time = sorted_items[0].publish_time
                self._save_last_fetch_time(latest_time)
                logger.info(f"[增量获取] 保存最新时间: {latest_time}, 共{len(items)}条")
            
            return items
            
        except Exception as e:
            logger.exception(f"增量获取失败: {e}")
            return []
    
    def _get_current_window_hours(self) -> float:
        """获取当前窗口大小（小时）"""
        # 阶段3：使用存储抽象层
        result = self._storage.get_state('realtime_news', 'window_hours')
        if result is not None:
            return float(result)
        return self.window_config['default_hours']
    
    def _save_current_window_hours(self, hours: float):
        """保存当前窗口大小"""
        # 阶段3：使用存储抽象层
        self._storage.save_state('realtime_news', 'window_hours', hours)
        logger.debug(f"保存窗口大小: {hours}h")
    
    def _do_fetch(self, params: dict) -> List[NewsItem]:
        """
        执行实际API请求（带熔断器保护）
        
        重构版本特性：
        - 熔断器防止级联故障
        - 指数退避重试
        """
        import requests
        
        # 使用熔断器保护API调用
        try:
            return self.circuit_breaker.call(self._do_fetch_internal, params)
        except CircuitBreakerOpenError:
            logger.error("熔断器开启，跳过本次API调用")
            return []
        except Exception as e:
            logger.exception(f"API调用失败: {e}")
            return []
    
    def _do_fetch_internal(self, params: dict) -> List[NewsItem]:
        """内部实际请求方法"""
        import requests
        
        # 确保配置已加载
        api_key, api_url = _ensure_config()
        
        logger.info(f"API请求参数: {params}")
        
        # 指数退避重试 - 重构版本特性
        max_retries = 3
        base_delay = 1
        
        for attempt in range(max_retries):
            try:
                resp = requests.get(api_url, params=params, timeout=15)
                
                if resp.status_code == 200:
                    break
                    
                if resp.status_code in [429, 503, 504]:  # 可重试错误
                    delay = base_delay * (2 ** attempt)
                    logger.warning(f"API返回{resp.status_code}，{delay}秒后重试({attempt+1}/{max_retries})")
                    time.sleep(delay)
                    continue
                else:
                    logger.error(f"API 请求失败: {resp.status_code}")
                    return []
                    
            except requests.exceptions.Timeout:
                delay = base_delay * (2 ** attempt)
                logger.warning(f"API超时，{delay}秒后重试({attempt+1}/{max_retries})")
                if attempt < max_retries - 1:
                    time.sleep(delay)
                else:
                    raise
            except Exception as e:
                logger.error(f"API请求异常: {e}")
                raise
        else:
            logger.error(f"API请求在{max_retries}次重试后失败")
            return []
        
        data = resp.json()
        
        # 处理两种可能的返回格式
        if isinstance(data, list):
            # 直接返回列表
            news_list = data
        elif isinstance(data, dict):
            # 包装格式
            if not data.get('success'):
                logger.error(f"API 返回错误: {data.get('message', '未知错误')}")
                return []
            news_list = data.get('data', [])
        else:
            logger.error(f"API 返回未知格式: {type(data)}")
            return []
        logger.info(f"获取到 {len(news_list)} 条新闻")
        
        # 转换为 NewsItem
        items = []
        for news in news_list:
            item = NewsItem(
                id=news.get('id', ''),
                title=news.get('title', ''),
                content=news.get('content', ''),
                publish_time=news.get('time', ''),
                source=news.get('source', ''),
                url=news.get('url', ''),
                is_important=news.get('is_important', 0),
                impact_score=news.get('impact_score', 0),  # 从API获取影响力分数
                sentiment=self._detect_sentiment(news.get('title', '') + news.get('content', '')),
                related_stocks=self._extract_stocks(news.get('content', ''))
            )
            items.append(item)
        
        # 更新最后获取时间为最后一条新闻的时间
        if items:
            self.last_fetch_time = items[0].publish_time
        return items
    
    def _calculate_next_window(self, current_hours: float, item_count: int) -> float:
        """
        计算下一次获取的时间窗口
        
        重构版本特性：自适应窗口调整
        - 数据量 >= max_count: 缩小窗口
        - 数据量 < target_count 且窗口 < default: 扩大窗口
        - 其他: 保持当前
        """
        cfg = self.window_config
        
        if item_count >= cfg['max_count']:
            # 数据太多，缩小窗口
            new_window = max(current_hours / 2, cfg['min_hours'])
            logger.info(f"数据量{item_count}>=阈值{cfg['max_count']}，窗口从{current_hours}h缩小到{new_window}h")
            return new_window
        elif item_count < cfg['target_count'] and current_hours < cfg['max_hours']:
            # 数据太少，扩大窗口
            new_window = min(current_hours * 1.5, cfg['max_hours'])
            logger.info(f"数据量{item_count}<目标{cfg['target_count']}，窗口从{current_hours}h扩大到{new_window}h")
            return new_window
        else:
            # 保持默认
            return cfg['default_hours']
    
    def _detect_sentiment(self, text: str) -> str:
        """简单情感分析"""
        positive_words = ['上涨', '大涨', '涨停', '利好', '突破', '创新高', '增长', '盈利', '预增']
        negative_words = ['下跌', '大跌', '跌停', '利空', '暴跌', '亏损', '预减', '风险', '警示']
        
        p_count = sum(1 for w in positive_words if w in text)
        n_count = sum(1 for w in negative_words if w in text)
        
        if p_count > n_count:
            return 'positive'
        elif n_count > p_count:
            return 'negative'
        return 'neutral'
    
    def _extract_stocks(self, text: str) -> List[str]:
        """从文本中提取股票代码"""
        import re
        # 匹配 6位数字代码（前后非数字或边界）
        codes = re.findall(r'(?<![\d])(\d{6})(?![\d])', text)
        return list(set(codes))  # 去重
    
    def save_to_db(self, news_list: List[NewsItem]) -> dict:
        """保存新闻到数据库"""
        if not news_list:
            return {"saved": 0, "skipped": 0, "errors": []}
        
        # 转换为数据库格式
        db_news = []
        for item in news_list:
            db_news.append({
                'source': f"realtime-news:{item.source}",
                'source_id': item.id,
                'title': item.title,
                'content': item.content,
                'url': item.url,
                'publish_time': item.publish_time,
                'impact_score': item.impact_score if item.impact_score > 0 else (80 if item.is_important else 50),
                'sentiment': item.sentiment,
                'category': 'realtime',
                'related_stocks': ','.join(item.related_stocks) if item.related_stocks else '',
                'related_sectors': '',
                'keywords': ''
            })
        
        return save_news_batch(db_news)
    
    def fetch_and_save(self, limit: int = 50, hours_back: int = 2) -> dict:
        """获取并保存新闻"""
        try:
            news_list = self.fetch_news(limit, hours_back)
            result = self.save_to_db(news_list)
            result['fetched'] = len(news_list)
            
            # 阶段2：更新成功计数
            self._update_stats(success=True)
            
            return result
        except Exception as e:
            # 阶段2：更新失败计数
            self._update_stats(success=False)
            raise
    
    def _update_stats(self, success: bool):
        """更新API调用统计（成功/失败计数）"""
        # 阶段3：使用存储抽象层
        counter_name = 'success' if success else 'fail'
        new_value = self._storage.increment_counter('realtime_news', counter_name)
        logger.debug(f"更新统计: {counter_name}={new_value}")


def get_realtime_news_for_push(minutes: int = 30, min_impact: int = 60) -> List[dict]:
    """
    获取需要推送的新闻
    
    Args:
        minutes: 最近多少分钟的新闻
        min_impact: 最低影响分数
        
    Returns:
        新闻列表
    """
    try:
        news = get_recent_news(hours=minutes/60, limit=100)
        
        # 过滤高影响且未推送的新闻
        filtered = []
        for n in news:
            if n.get('impact_score', 0) >= min_impact and not n.get('is_pushed', 0):
                filtered.append(dict(n))
        
        return filtered
        
    except Exception as e:
        logger.exception(f"获取推送新闻失败: {e}")
        return []


# 便捷函数
def fetch_and_save_news(limit: int = 50) -> dict:
    """便捷函数：获取并保存新闻"""
    api = RealtimeNewsAPI()
    return api.fetch_and_save(limit=limit)


if __name__ == "__main__":
    # 测试
    print("测试实时新闻 API...")
    api = RealtimeNewsAPI()
    
    # 获取新闻
    news = api.fetch_news(limit=5, hours_back=2)
    print(f"\n获取到 {len(news)} 条新闻:")
    
    for i, item in enumerate(news[:3], 1):
        print(f"\n{i}. [{item.source}] {item.title}")
        print(f"   时间: {item.publish_time}")
        print(f"   重要: {'是' if item.is_important else '否'}")
        print(f"   情感: {item.sentiment}")
        if item.related_stocks:
            print(f"   股票: {', '.join(item.related_stocks)}")
    
    # 保存到数据库
    if news:
        result = api.save_to_db(news)
        print(f"\n保存结果: {result}")
