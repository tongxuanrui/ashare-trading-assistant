"""
Kimi 双API协调客户端
支持 Kimi Code API + 平台API fallback
"""

import os
import sys
import time
import requests
from typing import List, Dict, Any, Optional
from datetime import datetime

class KimiDualClient:
    """
    Kimi 双API客户端
    
    优先级：
    1. Kimi Code API (199套餐) - 优先使用
    2. 平台API (OpenClaw内置) - fallback
    """
    
    def __init__(self):
        # Kimi Code 配置
        self.kimi_code_key = os.getenv('KIMI_CODE_API_KEY', '')
        self.kimi_code_base = 'https://api.kimi.com/coding/v1'
        self.kimi_code_model = 'kimi-for-coding'
        
        # 平台API配置（通过OpenClaw）
        self.use_platform = True
        
        # 统计
        self.stats = {
            'kimi_code_calls': 0,
            'platform_calls': 0,
            'kimi_code_errors': 0,
            'last_used': None
        }
    
    def _call_kimi_code(self, prompt: str, **kwargs) -> Dict[str, Any]:
        """调用Kimi Code API"""
        headers = {
            'Authorization': f'Bearer {self.kimi_code_key}',
            'Content-Type': 'application/json',
            'User-Agent': 'OpenClaw/1.0'  # 保持真实身份
        }
        
        data = {
            'model': self.kimi_code_model,
            'messages': [
                {'role': 'system', 'content': 'You are a professional stock analyst'},
                {'role': 'user', 'content': prompt}
            ],
            'max_tokens': kwargs.get('max_tokens', 4096),
            'temperature': kwargs.get('temperature', 0.7)
        }
        
        try:
            response = requests.post(
                f'{self.kimi_code_base}/chat/completions',
                headers=headers,
                json=data,
                timeout=60
            )
            
            if response.status_code == 200:
                result = response.json()
                self.stats['kimi_code_calls'] += 1
                return {
                    'success': True,
                    'data': result['choices'][0]['message']['content'],
                    'source': 'kimi_code',
                    'model': result.get('model'),
                    'usage': result.get('usage', {})
                }
            else:
                error_msg = response.json().get('error', {}).get('message', 'Unknown error')
                self.stats['kimi_code_errors'] += 1
                return {
                    'success': False,
                    'error': error_msg,
                    'status_code': response.status_code,
                    'source': 'kimi_code'
                }
                
        except Exception as e:
            self.stats['kimi_code_errors'] += 1
            return {
                'success': False,
                'error': str(e),
                'source': 'kimi_code'
            }
    
    def _call_platform(self, prompt: str, **kwargs) -> Dict[str, Any]:
        """调用平台API（通过当前对话的OpenClaw）"""
        try:
            # 这里通过当前对话的上下文调用
            # 实际使用时，平台API由OpenClaw自动处理
            self.stats['platform_calls'] += 1
            return {
                'success': True,
                'data': '[Platform API - Use current session]',
                'source': 'platform'
            }
        except Exception as e:
            return {
                'success': False,
                'error': str(e),
                'source': 'platform'
            }
    
    def chat(self, prompt: str, **kwargs) -> Dict[str, Any]:
        """
        智能选择API调用
        
        策略：
        1. 先尝试Kimi Code
        2. 失败或限流时，返回错误让上层处理（使用当前对话平台API）
        """
        self.stats['last_used'] = datetime.now().isoformat()
        
        # 尝试Kimi Code
        result = self._call_kimi_code(prompt, **kwargs)
        
        if result['success']:
            return result
        
        # Kimi Code失败，检查错误类型
        error = result.get('error', '').lower()
        status = result.get('status_code', 0)
        
        # 403 = 身份验证失败（非Coding Agent）
        # 429 = 限流
        # 401 = 密钥无效
        
        if status == 403:
            return {
                'success': False,
                'error': 'Kimi Code API requires official Coding Agent. Please use platform API.',
                'fallback_to_platform': True,
                'kimi_code_error': result['error']
            }
        elif status == 429:
            return {
                'success': False,
                'error': 'Kimi Code rate limited. Please use platform API.',
                'fallback_to_platform': True,
                'kimi_code_error': result['error']
            }
        else:
            return {
                'success': False,
                'error': f'Kimi Code error: {result["error"]}',
                'fallback_to_platform': True
            }
    
    def get_stats(self) -> Dict:
        """获取使用统计"""
        return self.stats


# 全局客户端实例
_kimi_dual_client = None

def get_kimi_dual_client() -> KimiDualClient:
    """获取双API客户端实例"""
    global _kimi_dual_client
    if _kimi_dual_client is None:
        _kimi_dual_client = KimiDualClient()
    return _kimi_dual_client


def kimi_dual_chat(prompt: str, **kwargs) -> Dict[str, Any]:
    """便捷函数：双API调用"""
    client = get_kimi_dual_client()
    return client.chat(prompt, **kwargs)


if __name__ == '__main__':
    # 测试
    import sys
    sys.stdout = open(sys.stdout.fileno(), mode='w', encoding='utf-8', buffering=1)
    
    print('Testing Kimi Dual API Client...')
    print()
    
    result = kimi_dual_chat('Hello, test the API')
    
    print(f"Success: {result['success']}")
    print(f"Source: {result.get('source', 'unknown')}")
    
    if result['success']:
        print(f"Response: {result['data'][:100]}...")
    else:
        print(f"Error: {result['error']}")
        if result.get('fallback_to_platform'):
            print("Fallback to platform API recommended")
    
    print()
    print("Stats:", get_kimi_dual_client().get_stats())
