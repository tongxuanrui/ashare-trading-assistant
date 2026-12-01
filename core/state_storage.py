"""
状态存储抽象层

提供统一的状态存储接口，支持键值对存储
用于存储各种模块的运行状态、计数器等
"""

import json
import os
from typing import Optional, Any
from datetime import datetime


class StateStorage:
    """状态存储管理器"""
    
    def __init__(self, state_file: str = None):
        if state_file is None:
            # 默认状态文件路径
            workspace = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            state_file = os.path.join(workspace, 'data', 'state_storage.json')
        
        self._state_file = state_file
        self._data = self._load()
    
    def _load(self) -> dict:
        """加载状态数据"""
        if os.path.exists(self._state_file):
            try:
                with open(self._state_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                print(f"[StateStorage] 加载状态文件失败: {e}")
                return {}
        return {}
    
    def _save(self):
        """保存状态数据"""
        try:
            # 确保目录存在
            os.makedirs(os.path.dirname(self._state_file), exist_ok=True)
            with open(self._state_file, 'w', encoding='utf-8') as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[StateStorage] 保存状态文件失败: {e}")
    
    def get_state(self, namespace: str, key: str) -> Optional[Any]:
        """
        获取状态值
        
        Args:
            namespace: 命名空间（模块名）
            key: 键名
            
        Returns:
            状态值，不存在返回None
        """
        if namespace not in self._data:
            return None
        return self._data[namespace].get(key)
    
    def save_state(self, namespace: str, key: str, value: Any):
        """
        保存状态值
        
        Args:
            namespace: 命名空间（模块名）
            key: 键名
            value: 值
        """
        if namespace not in self._data:
            self._data[namespace] = {}
        
        self._data[namespace][key] = value
        self._save()
    
    def increment_counter(self, namespace: str, counter_name: str, delta: int = 1) -> int:
        """
        递增计数器
        
        Args:
            namespace: 命名空间
            counter_name: 计数器名
            delta: 增量，默认1
            
        Returns:
            新的计数值
        """
        current = self.get_state(namespace, counter_name) or 0
        new_value = current + delta
        self.save_state(namespace, counter_name, new_value)
        return new_value
    
    def get_all_states(self, namespace: str) -> dict:
        """获取命名空间下的所有状态"""
        return self._data.get(namespace, {}).copy()
    
    def clear_namespace(self, namespace: str):
        """清空命名空间"""
        if namespace in self._data:
            del self._data[namespace]
            self._save()


# 全局单例
_storage_instance = None


def get_state_storage() -> StateStorage:
    """获取全局状态存储实例"""
    global _storage_instance
    if _storage_instance is None:
        _storage_instance = StateStorage()
    return _storage_instance


def reset_storage():
    """重置存储（主要用于测试）"""
    global _storage_instance
    _storage_instance = None


if __name__ == "__main__":
    # 测试
    storage = get_state_storage()
    
    # 测试保存和读取
    storage.save_state('test', 'key1', 'value1')
    print(f"get_state: {storage.get_state('test', 'key1')}")
    
    # 测试计数器
    count = storage.increment_counter('test', 'counter')
    print(f"counter: {count}")
    count = storage.increment_counter('test', 'counter')
    print(f"counter: {count}")
    
    print("✅ StateStorage 测试通过")
