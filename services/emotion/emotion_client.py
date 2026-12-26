"""
情绪分析 API 客户端
集成外部情绪分析服务
"""
import os
import json
import logging
import requests
from typing import Dict, Optional, List, Any
from datetime import datetime
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

# API 配置
EMOTION_API_URL = os.getenv('EMOTION_API_URL', '').strip()
EMOTION_API_KEY = os.getenv('EMOTION_API_KEY', '').strip()


class EmotionClient:
    """情绪分析 API 客户端"""
    
    def __init__(self, api_url: str = None, api_key: str = None):
        self.api_url = (api_url or EMOTION_API_URL).strip()
        self.api_key = (api_key or EMOTION_API_KEY).strip()
        self.headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {self.api_key}'
        }
    
    def analyze_text(self, text: str, analysis_type: str = 'market', 
                     symbol: str = None) -> Optional[Dict[str, Any]]:
        """
        分析单条文本的情绪
        
        Args:
            text: 要分析的文本
            analysis_type: 分析类型 (market/stock/news)
            symbol: 股票代码（可选）
            
        Returns:
            {
                'emotion_score': 65,      # 0-100
                'emotion_label': '乐观',
                'confidence': 0.85,
                'keywords': ['大涨', '突破'],
                'sentiment': 'positive',
                'analyzed_at': datetime
            }
        """
        if not self.api_key or not self.api_url:
            return None
        try:
            host = (urlsplit(self.api_url).hostname or '').rstrip('.')
            if not host or host == 'emotion.example.com':
                return None
            payload = {
                'text': text,
                'type': analysis_type
            }
            if symbol:
                payload['symbol'] = symbol
            
            response = requests.post(
                self.api_url,
                headers=self.headers,
                json=payload,
                timeout=10
            )
            response.raise_for_status()
            
            result = response.json()
            result['analyzed_at'] = datetime.now().isoformat()
            
            logger.info(f"情绪分析完成: score={result.get('emotion_score')}, "
                       f"label={result.get('emotion_label')}")
            return result
            
        except requests.exceptions.RequestException as e:
            logger.error(f"情绪分析 API 请求失败: {e}")
            return None
        except Exception as e:
            logger.error(f"情绪分析异常: {e}")
            return None
    
    def analyze_batch(self, texts: List[Dict[str, str]]) -> List[Optional[Dict]]:
        """
        批量分析文本
        
        Args:
            texts: [{'text': '...', 'type': 'news', 'symbol': '000001'}, ...]
            
        Returns:
            情绪分析结果列表
        """
        results = []
        for item in texts:
            result = self.analyze_text(
                text=item.get('text', ''),
                analysis_type=item.get('type', 'market'),
                symbol=item.get('symbol')
            )
            results.append(result)
        return results
    
    def analyze_news(self, title: str, content: str = '', 
                     symbol: str = None) -> Optional[Dict[str, Any]]:
        """专门分析新闻情绪"""
        text = f"{title} {content}".strip()
        return self.analyze_text(text, analysis_type='news', symbol=symbol)
    
    def get_market_emotion(self, market_summary: str) -> Optional[Dict[str, Any]]:
        """
        分析市场整体情绪
        
        Args:
            market_summary: 市场概况文本（涨跌停数、板块表现等）
        """
        return self.analyze_text(market_summary, analysis_type='market')


# 全局客户端实例
_emotion_client = None

def get_emotion_client() -> EmotionClient:
    """获取情绪分析客户端（单例）"""
    global _emotion_client
    if _emotion_client is None:
        _emotion_client = EmotionClient()
    return _emotion_client


def analyze_text(text: str, analysis_type: str = 'market', 
                 symbol: str = None) -> Optional[Dict[str, Any]]:
    """便捷函数：分析文本情绪"""
    client = get_emotion_client()
    return client.analyze_text(text, analysis_type, symbol)


def analyze_news(title: str, content: str = '', 
                 symbol: str = None) -> Optional[Dict[str, Any]]:
    """便捷函数：分析新闻情绪"""
    client = get_emotion_client()
    return client.analyze_news(title, content, symbol)
