"""
异常体系

定义统一的异常类型，便于错误处理
"""


class NewsException(Exception):
    """新闻服务基础异常"""
    
    def __init__(self, message: str, source: str = None, details: dict = None):
        super().__init__(message)
        self.message = message
        self.source = source
        self.details = details or {}


class FetchException(NewsException):
    """数据获取异常"""
    
    def __init__(self, message: str, source: str = None, 
                 url: str = None, status_code: int = None, retry_count: int = 0):
        super().__init__(message, source)
        self.url = url
        self.status_code = status_code
        self.retry_count = retry_count


class ParseException(NewsException):
    """数据解析异常"""
    
    def __init__(self, message: str, source: str = None, raw_data: dict = None):
        super().__init__(message, source)
        self.raw_data = raw_data


class ValidationException(NewsException):
    """数据验证异常"""
    pass


class ConfigException(NewsException):
    """配置异常"""
    pass


class RegistryException(NewsException):
    """注册表异常"""
    pass
