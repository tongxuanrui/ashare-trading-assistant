"""
统一注册表

管理所有组件的注册和发现
"""

from typing import Dict, Type, TypeVar, Callable
from services.news.exceptions import RegistryException

T = TypeVar('T')


class ComponentRegistry:
    """
    通用组件注册表
    
    线程安全的组件注册和发现
    """
    
    def __init__(self, name: str):
        self._name = name
        self._registry: Dict[str, Type] = {}
    
    def register(self, key: str, cls: Type[T]) -> Type[T]:
        """
        注册组件
        
        Args:
            key: 唯一标识
            cls: 组件类
            
        Returns:
            cls: 返回原类（支持装饰器语法）
        """
        if key in self._registry:
            raise RegistryException(f"{self._name} '{key}' 已存在")
        
        self._registry[key] = cls
        return cls
    
    def get(self, key: str) -> Type[T]:
        """
        获取组件
        
        Args:
            key: 组件标识
            
        Returns:
            Type[T]: 组件类
            
        Raises:
            RegistryException: 组件不存在
        """
        if key not in self._registry:
            raise RegistryException(f"{self._name} '{key}' 未注册")
        return self._registry[key]
    
    def get_or_none(self, key: str) -> Type[T]:
        """获取组件，不存在返回None"""
        return self._registry.get(key)
    
    def get_all(self) -> Dict[str, Type]:
        """获取所有已注册组件"""
        return dict(self._registry)
    
    def keys(self):
        """获取所有key"""
        return list(self._registry.keys())
    
    def __contains__(self, key: str) -> bool:
        return key in self._registry
    
    def __len__(self) -> int:
        return len(self._registry)


# 全局注册表实例
SourceRegistry = ComponentRegistry("数据源")
CleanerRegistry = ComponentRegistry("清洗器")
CrawlerRegistry = ComponentRegistry("爬虫")
FilterRegistry = ComponentRegistry("过滤器")
RepositoryRegistry = ComponentRegistry("存储")


# 装饰器语法糖
def register_source(cls: Type[T]) -> Type[T]:
    """注册数据源"""
    return SourceRegistry.register(cls.source, cls)


def register_cleaner(cls: Type[T]) -> Type[T]:
    """注册清洗器"""
    return CleanerRegistry.register(cls.source, cls)


def register_crawler(cls: Type[T]) -> Type[T]:
    """注册爬虫"""
    return CrawlerRegistry.register(cls.source, cls)


def register_filter(name: str):
    """注册过滤器"""
    def decorator(cls: Type[T]) -> Type[T]:
        return FilterRegistry.register(name, cls)
    return decorator


def register_repository(name: str):
    """注册存储"""
    def decorator(cls: Type[T]) -> Type[T]:
        return RepositoryRegistry.register(name, cls)
    return decorator


# 工厂函数
def create_source(source: str, **kwargs):
    """创建数据源实例"""
    cls = SourceRegistry.get(source)
    return cls(**kwargs)


def create_cleaner(source: str, **kwargs):
    """创建清洗器实例"""
    cls = CleanerRegistry.get(source)
    return cls(**kwargs)


def create_crawler(source: str, **kwargs):
    """创建爬虫实例"""
    cls = CrawlerRegistry.get(source)
    return cls(**kwargs)


def create_filter(name: str, **kwargs):
    """创建过滤器实例"""
    cls = FilterRegistry.get(name)
    return cls(**kwargs)


def create_repository(name: str, **kwargs):
    """创建存储实例"""
    cls = RepositoryRegistry.get(name)
    return cls(**kwargs)
