"""
Kimi Code API 客户端
使用 anthropic-messages 协议
"""

import os
import requests
from typing import Dict, Any

class KimiCodeClient:
    """
    Kimi Code API 客户端
    使用 anthropic-messages 协议
    """
    
    def __init__(self, api_key: str = None):
        self.api_key = api_key or os.getenv('KIMI_CODE_API_KEY')
        self.base_url = 'https://api.kimi.com/coding'
        self.model = 'kimi-for-coding'
        
    def chat(self, prompt: str, **kwargs) -> Dict[str, Any]:
        """
        调用 Kimi Code API
        
        Args:
            prompt: 用户输入
            
        Returns:
            响应结果
        """
        try:
            headers = {
                'Authorization': f'Bearer {self.api_key}',
                'Content-Type': 'application/json',

            }
            
            data = {
                'model': self.model,
                'messages': [
                    {'role': 'system', 'content': 'You are a professional stock analyst'},
                    {'role': 'user', 'content': prompt}
                ],
                'max_tokens': kwargs.get('max_tokens', 4096),
                'temperature': kwargs.get('temperature', 0.7)
            }
            
            response = requests.post(
                f'{self.base_url}/v1/chat/completions',
                headers=headers,
                json=data,
                timeout=60
            )
            
            if response.status_code == 200:
                result = response.json()
                return {
                    'success': True,
                    'data': result['choices'][0]['message']['content'],
                    'model': result.get('model'),
                    'usage': result.get('usage', {})
                }
            else:
                return {
                    'success': False,
                    'error': f'Status {response.status_code}: {response.text}'
                }
                
        except Exception as e:
            return {
                'success': False,
                'error': str(e)
            }


# 便捷函数
def kimi_code_chat(prompt: str, **kwargs) -> Dict[str, Any]:
    """便捷函数：调用Kimi Code"""
    client = KimiCodeClient()
    return client.chat(prompt, **kwargs)


if __name__ == '__main__':
    # 测试
    import sys
    sys.stdout = open(sys.stdout.fileno(), mode='w', encoding='utf-8', buffering=1)
    
    print('Testing Kimi Code API...')
    
    # 设置密钥
    os.environ['KIMI_CODE_API_KEY'] = ''
    
    result = kimi_code_chat('Hello, test the API')
    
    if result['success']:
        print(f'Success: {result["data"][:100]}...')
    else:
        print(f'Failed: {result["error"]}')
