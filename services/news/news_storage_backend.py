"""
新闻存储抽象层 (News Storage Abstraction Layer)

阶段3整合目标：
- 统一所有存储操作接口
- 支持多种后端（数据库、文件、内存）
- 向后兼容现有代码
- 便于未来扩展（如Redis、MongoDB等）
"""

from abc import ABC, abstractmethod
from typing import List, Dict, Optional, Any, Tuple
from datetime import datetime
import logging

logger = logging.getLogger(__name__)


class NewsStorageBackend(ABC):
    """存储后端抽象基类"""
    
    @abstractmethod
    def save_news_batch(self, news_list: List[Dict]) -> Tuple[int, int]:
        """
        批量保存新闻
        
        Returns:
            (新增数量, 重复数量)
        """
        pass
    
    @abstractmethod
    def get_recent_news(self, hours: int = 2, limit: int = 50) -> List[Dict]:
        """获取最近的新闻"""
        pass
    
    @abstractmethod
    def save_state(self, api_name: str, key: str, value: Any) -> bool:
        """保存状态"""
        pass
    
    @abstractmethod
    def get_state(self, api_name: str, key: str, default: Any = None) -> Any:
        """获取状态"""
        pass
    
    @abstractmethod
    def increment_counter(self, api_name: str, counter_name: str, delta: int = 1) -> int:
        """增加计数器"""
        pass
    
    @abstractmethod
    def get_counter(self, api_name: str, counter_name: str) -> int:
        """获取计数器值"""
        pass


class DatabaseStorageBackend(NewsStorageBackend):
    """数据库存储后端 - 生产环境使用"""
    
    def __init__(self):
        self._conn = None
    
    def _get_conn(self):
        """获取数据库连接（延迟加载）"""
        if self._conn is None:
            from core.database import get_conn
            self._conn = get_conn()
        return self._conn
    
    def save_news_batch(self, news_list: List[Dict]) -> Tuple[int, int]:
        """批量保存新闻到数据库"""
        if not news_list:
            return 0, 0
        
        try:
            from core.database import save_news_batch
            return save_news_batch(news_list)
        except Exception as e:
            logger.error(f"Database save_news_batch failed: {e}")
            raise
    
    def get_recent_news(self, hours: int = 2, limit: int = 50) -> List[Dict]:
        """从数据库获取最近新闻"""
        try:
            from core.database import get_recent_news
            return get_recent_news(hours=hours, limit=limit)
        except Exception as e:
            logger.error(f"Database get_recent_news failed: {e}")
            return []
    
    def save_state(self, api_name: str, key: str, value: Any) -> bool:
        """保存状态到数据库"""
        try:
            conn = self._get_conn()
            
            # 将key映射到实际列名
            column_map = {
                'last_fetch_time': 'last_fetch_time',
                'window_hours': 'window_hours',
            }
            
            if key not in column_map:
                logger.warning(f"Unknown state key: {key}")
                return False
            
            column = column_map[key]
            
            conn.execute(f'''
                INSERT INTO api_crawl_state (api_name, {column}, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(api_name) DO UPDATE SET
                    {column} = excluded.{column},
                    updated_at = excluded.updated_at
            ''', (api_name, value, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
            conn.commit()
            return True
        except Exception as e:
            logger.error(f"Database save_state failed: {e}")
            return False
    
    def get_state(self, api_name: str, key: str, default: Any = None) -> Any:
        """从数据库获取状态"""
        try:
            conn = self._get_conn()
            
            column_map = {
                'last_fetch_time': 'last_fetch_time',
                'window_hours': 'window_hours',
            }
            
            if key not in column_map:
                return default
            
            column = column_map[key]
            
            row = conn.execute(
                f'SELECT {column} FROM api_crawl_state WHERE api_name=?',
                (api_name,)
            ).fetchone()
            
            if row and row[0] is not None:
                return row[0]
            return default
        except Exception as e:
            logger.error(f"Database get_state failed: {e}")
            return default
    
    def increment_counter(self, api_name: str, counter_name: str, delta: int = 1) -> int:
        """增加数据库计数器"""
        try:
            conn = self._get_conn()
            
            column_map = {
                'success': 'success_count',
                'fail': 'fail_count',
            }
            
            if counter_name not in column_map:
                logger.warning(f"Unknown counter: {counter_name}")
                return 0
            
            column = column_map[counter_name]
            
            conn.execute(f'''
                INSERT INTO api_crawl_state (api_name, {column}, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(api_name) DO UPDATE SET
                    {column} = {column} + ?,
                    updated_at = excluded.updated_at
            ''', (api_name, delta, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), delta))
            conn.commit()
            
            # 返回新值
            row = conn.execute(
                f'SELECT {column} FROM api_crawl_state WHERE api_name=?',
                (api_name,)
            ).fetchone()
            
            return row[0] if row and row[0] else 0
        except Exception as e:
            logger.error(f"Database increment_counter failed: {e}")
            return 0
    
    def get_counter(self, api_name: str, counter_name: str) -> int:
        """获取数据库计数器值"""
        try:
            conn = self._get_conn()
            
            column_map = {
                'success': 'success_count',
                'fail': 'fail_count',
            }
            
            if counter_name not in column_map:
                return 0
            
            column = column_map[counter_name]
            
            row = conn.execute(
                f'SELECT {column} FROM api_crawl_state WHERE api_name=?',
                (api_name,)
            ).fetchone()
            
            return row[0] if row and row[0] else 0
        except Exception as e:
            logger.error(f"Database get_counter failed: {e}")
            return 0


class FileStorageBackend(NewsStorageBackend):
    """文件存储后端 - 向后兼容/备用"""
    
    def __init__(self, state_dir: str = None):
        import os
        self.state_dir = state_dir or os.path.expanduser('~/.openclaw')
        os.makedirs(self.state_dir, exist_ok=True)
    
    def _get_state_file(self, api_name: str) -> str:
        """获取状态文件路径"""
        import os
        return os.path.join(self.state_dir, f'{api_name}_state.json')
    
    def _load_state(self, api_name: str) -> Dict:
        """加载状态文件"""
        import json
        import os
        
        file_path = self._get_state_file(api_name)
        if os.path.exists(file_path):
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.warning(f"Failed to load state file: {e}")
        return {}
    
    def _save_state_file(self, api_name: str, state: Dict):
        """保存状态文件"""
        import json
        
        file_path = self._get_state_file(api_name)
        try:
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save state file: {e}")
    
    def save_news_batch(self, news_list: List[Dict]) -> Tuple[int, int]:
        """文件存储不支持新闻保存，返回失败"""
        logger.warning("FileStorageBackend does not support news storage")
        return 0, 0
    
    def get_recent_news(self, hours: int = 2, limit: int = 50) -> List[Dict]:
        """文件存储不支持新闻获取，返回空列表"""
        return []
    
    def save_state(self, api_name: str, key: str, value: Any) -> bool:
        """保存状态到文件"""
        try:
            state = self._load_state(api_name)
            state[key] = value
            state['updated_at'] = datetime.now().isoformat()
            self._save_state_file(api_name, state)
            return True
        except Exception as e:
            logger.error(f"File save_state failed: {e}")
            return False
    
    def get_state(self, api_name: str, key: str, default: Any = None) -> Any:
        """从文件获取状态"""
        try:
            state = self._load_state(api_name)
            return state.get(key, default)
        except Exception as e:
            logger.error(f"File get_state failed: {e}")
            return default
    
    def increment_counter(self, api_name: str, counter_name: str, delta: int = 1) -> int:
        """增加文件计数器"""
        try:
            state = self._load_state(api_name)
            
            # 使用嵌套字典存储计数器
            if 'counters' not in state:
                state['counters'] = {}
            
            current = state['counters'].get(counter_name, 0)
            new_value = current + delta
            state['counters'][counter_name] = new_value
            state['updated_at'] = datetime.now().isoformat()
            
            self._save_state_file(api_name, state)
            return new_value
        except Exception as e:
            logger.error(f"File increment_counter failed: {e}")
            return 0
    
    def get_counter(self, api_name: str, counter_name: str) -> int:
        """获取文件计数器值"""
        try:
            state = self._load_state(api_name)
            return state.get('counters', {}).get(counter_name, 0)
        except Exception as e:
            logger.error(f"File get_counter failed: {e}")
            return 0


class HybridStorageBackend(NewsStorageBackend):
    """
    混合存储后端 - 优先数据库，失败时回退到文件
    
    这是阶段3的主要实现，提供：
    - 生产环境使用数据库
    - 数据库不可用时自动回退到文件
    - 完全向后兼容
    """
    
    def __init__(self, state_dir: str = None):
        self.db_backend = DatabaseStorageBackend()
        self.file_backend = FileStorageBackend(state_dir)
        self._db_available = True
    
    def _try_db(self, operation, fallback_operation=None, default_return=None):
        """
        尝试数据库操作，失败时回退
        
        Args:
            operation: 数据库操作函数
            fallback_operation: 回退操作函数
            default_return: 默认返回值
        """
        if self._db_available:
            try:
                return operation()
            except Exception as e:
                logger.warning(f"Database operation failed, falling back to file: {e}")
                self._db_available = False
        
        # 回退到文件
        if fallback_operation:
            try:
                return fallback_operation()
            except Exception as e:
                logger.error(f"Fallback operation also failed: {e}")
        
        return default_return
    
    def save_news_batch(self, news_list: List[Dict]) -> Tuple[int, int]:
        """保存新闻 - 只使用数据库"""
        # 新闻必须存数据库，文件不支持
        return self._try_db(
            lambda: self.db_backend.save_news_batch(news_list),
            default_return=(0, 0)
        )
    
    def get_recent_news(self, hours: int = 2, limit: int = 50) -> List[Dict]:
        """获取新闻 - 只使用数据库"""
        return self._try_db(
            lambda: self.db_backend.get_recent_news(hours, limit),
            default_return=[]
        )
    
    def save_state(self, api_name: str, key: str, value: Any) -> bool:
        """保存状态 - 优先数据库，回退文件"""
        # 先尝试数据库
        db_result = self._try_db(
            lambda: self.db_backend.save_state(api_name, key, value),
            default_return=False
        )
        
        # 数据库失败时，文件作为备份
        if not db_result or not self._db_available:
            return self.file_backend.save_state(api_name, key, value)
        
        return True
    
    def get_state(self, api_name: str, key: str, default: Any = None) -> Any:
        """获取状态 - 优先数据库，回退文件"""
        # 先尝试数据库
        result = self._try_db(
            lambda: self.db_backend.get_state(api_name, key, default),
            default_return=None
        )
        
        # 数据库无值或失败时，尝试文件
        if result is None:
            result = self.file_backend.get_state(api_name, key, default)
        
        return result
    
    def increment_counter(self, api_name: str, counter_name: str, delta: int = 1) -> int:
        """增加计数器 - 优先数据库，回退文件"""
        # 先尝试数据库
        db_result = self._try_db(
            lambda: self.db_backend.increment_counter(api_name, counter_name, delta),
            default_return=0
        )
        
        # 数据库失败时，使用文件
        if not self._db_available:
            return self.file_backend.increment_counter(api_name, counter_name, delta)
        
        return db_result
    
    def get_counter(self, api_name: str, counter_name: str) -> int:
        """获取计数器 - 优先数据库，回退文件"""
        # 先尝试数据库
        result = self._try_db(
            lambda: self.db_backend.get_counter(api_name, counter_name),
            default_return=0
        )
        
        # 如果数据库返回0（可能是真的0或失败），检查文件
        if result == 0 and not self._db_available:
            return self.file_backend.get_counter(api_name, counter_name)
        
        return result


# 全局存储实例（单例模式）
_storage_instance: Optional[NewsStorageBackend] = None


def get_storage() -> NewsStorageBackend:
    """
    获取存储后端实例（单例）
    
    默认使用混合存储（数据库优先，文件回退）
    """
    global _storage_instance
    if _storage_instance is None:
        _storage_instance = HybridStorageBackend()
    return _storage_instance


def set_storage(backend: NewsStorageBackend):
    """
    设置自定义存储后端
    
    用于测试或特殊场景
    """
    global _storage_instance
    _storage_instance = backend


# 便捷函数 - 保持向后兼容
def save_news_batch(news_list: List[Dict]) -> Tuple[int, int]:
    """便捷函数：批量保存新闻"""
    return get_storage().save_news_batch(news_list)


def get_recent_news(hours: int = 2, limit: int = 50) -> List[Dict]:
    """便捷函数：获取最近新闻"""
    return get_storage().get_recent_news(hours, limit)
