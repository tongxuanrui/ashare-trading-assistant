"""
Kimi 多Key轮询客户端
支持多个API密钥自动切换，可扩展
"""

import os
import time
import random
from typing import List, Optional, Dict, Any
from datetime import datetime

class KimiClient:
    """
    Kimi API 客户端 - 多Key轮询
    
    特性：
    - 支持多个API密钥
    - 自动切换（遇到限制时）
    - 轮询负载均衡
    - 可动态添加密钥
    """
    
    def __init__(self, switch_threshold: int = 3):
        """
        初始化
        
        Args:
            switch_threshold: 连续错误几次后切换密钥（默认3次）
        """
        self.api_keys: List[str] = []
        self.current_index: int = 0
        self.switch_threshold = switch_threshold
        self.error_counts: Dict[int, int] = {}  # 记录每个key的错误次数
        self.usage_stats: Dict[int, Dict] = {}  # 使用统计
        
        # 从环境变量加载密钥（逗号分隔）
        self._load_keys_from_env()
        
        # 确保平台API作为最后的fallback
        self._ensure_platform_fallback()
    
    def _load_keys_from_env(self):
        """从环境变量加载API密钥"""
        # 支持多个环境变量名
        env_vars = ['KIMI_API_KEYS', 'KIMI_API_KEY', 'MOONSHOT_API_KEYS']
        
        for var in env_vars:
            keys = os.getenv(var, '')
            if keys:
                # 逗号分隔多个key
                for key in keys.split(','):
                    key = key.strip()
                    if key and key not in self.api_keys:
                        self.api_keys.append(key)
                        idx = len(self.api_keys) - 1
                        self.error_counts[idx] = 0
                        self.usage_stats[idx] = {
                            'total_calls': 0,
                            'success_calls': 0,
                            'failed_calls': 0,
                            'last_used': None
                        }
                break
        
        # 如果没有找到任何key，至少使用平台API
        if not self.api_keys:
            print('[KimiClient] Warning: No 199 package keys found, will use platform API only')
        else:
            print(f'[KimiClient] Loaded {len(self.api_keys)} 199 package keys')
    
    def _ensure_platform_fallback(self):
        """确保平台API作为最后的fallback"""
        platform_key = os.getenv('OPENCLAW_API_KEY') or os.getenv('KIMI_PLATFORM_KEY') or os.getenv('MOONSHOT_API_KEY')
        
        if platform_key:
            # 标记为平台API（加前缀便于识别）
            platform_key_marked = f'platform_{platform_key}'
            if platform_key_marked not in self.api_keys:
                self.api_keys.append(platform_key_marked)
                idx = len(self.api_keys) - 1
                self.error_counts[idx] = 0
                self.usage_stats[idx] = {
                    'total_calls': 0,
                    'success_calls': 0,
                    'failed_calls': 0,
                    'last_used': None,
                    'is_platform': True  # 标记为平台API
                }
                print(f'[KimiClient] Added platform API as fallback (key {idx})')
        else:
            print('[KimiClient] Warning: No platform API key found')
    
    def add_key(self, api_key: str) -> int:
        """
        动态添加新的API密钥
        
        Args:
            api_key: 新的API密钥
            
        Returns:
            新密钥的索引
        """
        if api_key in self.api_keys:
            return self.api_keys.index(api_key)
        
        self.api_keys.append(api_key)
        idx = len(self.api_keys) - 1
        self.error_counts[idx] = 0
        self.usage_stats[idx] = {
            'total_calls': 0,
            'success_calls': 0,
            'failed_calls': 0,
            'last_used': None
        }
        
        print(f'[KimiClient] Added new API key, total: {len(self.api_keys)}')
        return idx
    
    def remove_key(self, index: int) -> bool:
        """移除指定索引的密钥"""
        if 0 <= index < len(self.api_keys):
            self.api_keys.pop(index)
            # 重新索引
            new_error_counts = {}
            new_usage_stats = {}
            for i, (k, v) in enumerate(self.error_counts.items()):
                if k != index:
                    new_idx = i if i < index else i - 1
                    new_error_counts[new_idx] = v
                    new_usage_stats[new_idx] = self.usage_stats[k]
            self.error_counts = new_error_counts
            self.usage_stats = new_usage_stats
            
            # 调整当前索引
            if self.current_index >= len(self.api_keys):
                self.current_index = 0
            
            return True
        return False
    
    def _get_current_key(self) -> str:
        """获取当前使用的API密钥"""
        if not self.api_keys:
            raise ValueError('No API keys available')
        return self.api_keys[self.current_index]
    
    def _switch_to_next_key(self):
        """切换到下一个密钥（轮询）"""
        old_index = self.current_index
        self.current_index = (self.current_index + 1) % len(self.api_keys)
        self.error_counts[self.current_index] = 0  # 重置新key的错误计数
        
        print(f'[KimiClient] Switched from key {old_index} to key {self.current_index}')
    
    def _should_switch(self, error_code: Optional[int] = None) -> bool:
        """判断是否应该切换密钥"""
        # 429 Too Many Requests 或 401/403 授权问题
        if error_code in [429, 401, 403]:
            return True
        
        # 连续错误超过阈值
        if self.error_counts.get(self.current_index, 0) >= self.switch_threshold:
            return True
        
        return False
    
    def chat(self, prompt: str, **kwargs) -> Dict[str, Any]:
        """
        发送聊天请求（自动切换密钥）
        
        Args:
            prompt: 提示词
            **kwargs: 其他参数
            
        Returns:
            API响应
        """
        max_retries = len(self.api_keys)  # 最多尝试所有key
        
        for attempt in range(max_retries):
            try:
                key = self._get_current_key()
                
                # 这里调用实际的Kimi API
                # response = call_kimi_api(prompt, key, **kwargs)
                
                # 模拟调用（实际实现需要替换）
                response = self._call_api(prompt, key, **kwargs)
                
                # 成功，更新统计
                self.error_counts[self.current_index] = 0
                self.usage_stats[self.current_index]['total_calls'] += 1
                self.usage_stats[self.current_index]['success_calls'] += 1
                self.usage_stats[self.current_index]['last_used'] = datetime.now()
                
                return {
                    'success': True,
                    'data': response,
                    'key_index': self.current_index,
                    'attempt': attempt + 1
                }
                
            except Exception as e:
                error_code = getattr(e, 'code', None)
                
                # 记录错误
                self.error_counts[self.current_index] = self.error_counts.get(self.current_index, 0) + 1
                self.usage_stats[self.current_index]['total_calls'] += 1
                self.usage_stats[self.current_index]['failed_calls'] += 1
                
                print(f'[KimiClient] Key {self.current_index} failed (attempt {attempt+1}): {e}')
                
                # 判断是否切换
                if self._should_switch(error_code) and attempt < max_retries - 1:
                    self._switch_to_next_key()
                else:
                    # 所有key都失败，抛出错误
                    raise Exception(f'All API keys failed. Last error: {e}')
        
        # 所有key都失败
        raise Exception('All API keys failed')
    
    def _call_api(self, prompt: str, api_key: str, **kwargs) -> Any:
        """
        实际调用Kimi API
        
        支持两种方式：
        1. Kimi 199套餐API（moonshot.cn）
        2. 平台API（OpenClaw内置）
        """
        import openai
        import requests
        
        # 判断是否是平台API（通过key格式）
        is_platform_api = api_key.startswith('platform_')
        
        try:
            if is_platform_api:
                # 使用平台API（当前对话用的接口）
                return self._call_platform_api(prompt, **kwargs)
            else:
                # 使用Kimi官方API
                return self._call_kimi_api(prompt, api_key, **kwargs)
                
        except Exception as e:
            # 记录错误并抛出
            error_code = getattr(e, 'status_code', None) or getattr(e, 'code', 0)
            e.code = error_code
            raise
    
    def _call_kimi_api(self, prompt: str, api_key: str, **kwargs) -> Any:
        """调用Kimi官方API（199套餐）"""
        import openai
        
        client = openai.OpenAI(
            api_key=api_key,
            base_url="https://api.moonshot.cn/v1"
        )
        
        response = client.chat.completions.create(
            model=kwargs.get('model', 'moonshot-v1-8k'),
            messages=[
                {"role": "system", "content": "你是专业的A股投资分析师"},
                {"role": "user", "content": prompt}
            ],
            temperature=kwargs.get('temperature', 0.7),
            max_tokens=kwargs.get('max_tokens', 2000)
        )
        
        return response.choices[0].message.content
    
    def _call_platform_api(self, prompt: str, **kwargs) -> Any:
        """
        调用平台API（OpenClaw内置接口）
        
        这是当前对话使用的API，作为最后的fallback
        """
        # 获取平台API配置
        platform_key = os.getenv('OPENCLAW_API_KEY') or os.getenv('KIMI_PLATFORM_KEY')
        
        if not platform_key:
            raise ValueError('Platform API key not found')
        
        # 使用OpenClaw的API接口
        # 这里调用实际的API接口
        import requests
        
        response = requests.post(
            "https://api.openclaw.ai/v1/chat/completions",  # 示例URL
            headers={
                "Authorization": f"Bearer {platform_key}",
                "Content-Type": "application/json"
            },
            json={
                "model": kwargs.get('model', 'moonshot-v1-8k'),
                "messages": [
                    {"role": "system", "content": "你是专业的A股投资分析师"},
                    {"role": "user", "content": prompt}
                ],
                "temperature": kwargs.get('temperature', 0.7),
                "max_tokens": kwargs.get('max_tokens', 2000)
            },
            timeout=60
        )
        
        if response.status_code == 200:
            return response.json()['choices'][0]['message']['content']
        else:
            raise Exception(f'Platform API error: {response.status_code}')
    
    def get_stats(self) -> Dict:
        """获取使用统计"""
        return {
            'total_keys': len(self.api_keys),
            'current_key': self.current_index,
            'error_counts': self.error_counts.copy(),
            'usage_stats': self.usage_stats.copy()
        }


# 全局实例
_kimi_client = None

def get_kimi_client() -> KimiClient:
    """获取全局Kimi客户端实例"""
    global _kimi_client
    if _kimi_client is None:
        _kimi_client = KimiClient()
    return _kimi_client


def kimi_chat(prompt: str, **kwargs) -> Dict[str, Any]:
    """
    便捷的聊天函数
    
    使用示例：
        response = kimi_chat("分析这只股票")
        if response['success']:
            print(response['data'])
    """
    client = get_kimi_client()
    return client.chat(prompt, **kwargs)


if __name__ == '__main__':
    # 测试
    print('KimiClient initialized')
    print('Usage: from core.kimi_client import kimi_chat')
    print('       response = kimi_chat("your prompt")')
