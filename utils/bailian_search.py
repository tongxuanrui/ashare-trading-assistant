"""
阿里百炼网页搜索 - 便捷封装
替代默认web_search
"""
import os
import json
import urllib.request
import ssl

DASHSCOPE_API_KEY = os.getenv('DASHSCOPE_API_KEY')
API_URL = "https://dashscope.aliyuncs.com/api/v1/services/aigc/text-generation/generation"

def bailian_search(query: str, count: int = 5) -> str:
    """
    使用阿里百炼进行网页搜索
    
    Args:
        query: 搜索关键词
        count: 结果数量（默认5，最大20）
    
    Returns:
        搜索结果文本
    """
    if not DASHSCOPE_API_KEY:
        return "Error: DASHSCOPE_API_KEY not set"
    
    # 创建SSL上下文（忽略证书验证）
    ssl_context = ssl.create_default_context()
    ssl_context.check_hostname = False
    ssl_context.verify_mode = ssl.CERT_NONE
    
    # 构建请求
    headers = {
        "Authorization": f"Bearer {DASHSCOPE_API_KEY}",
        "Content-Type": "application/json"
    }
    
    data = {
        "model": "qwen-turbo",
        "input": {
            "messages": [
                {
                    "role": "system",
                    "content": "You are a helpful assistant with web search capability."
                },
                {
                    "role": "user",
                    "content": f"搜索: {query}"
                }
            ]
        },
        "parameters": {
            "enable_search": True,
            "search_options": {
                "enable_source": True,
                "max_token": 2000
            }
        }
    }
    
    try:
        req = urllib.request.Request(
            API_URL,
            data=json.dumps(data).encode('utf-8'),
            headers=headers,
            method='POST'
        )
        
        with urllib.request.urlopen(req, context=ssl_context, timeout=30) as response:
            result = json.loads(response.read().decode('utf-8'))
            
            if 'output' in result and 'text' in result['output']:
                return result['output']['text']
            else:
                return f"Error: Unexpected response format: {result}"
                
    except Exception as e:
        return f"Error: {str(e)}"


# 便捷函数
def search(query: str, count: int = 5) -> str:
    """快速搜索"""
    return bailian_search(query, count)


if __name__ == '__main__':
    # 测试
    print('阿里百炼搜索测试')
    print('=' * 60)
    
    result = search("A股今日行情", 3)
    print(result[:500] if len(result) > 500 else result)
