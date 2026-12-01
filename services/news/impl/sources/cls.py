"""
财联社数据源 - 实际实现

使用财联社公开API获取电报数据
"""

import json
import logging
import re
from datetime import datetime
from typing import List, Dict, Any

import requests

from services.news.core import BaseSource
from services.news.models import RawData


logger = logging.getLogger("news.cls")


class CaiLianSheSource(BaseSource):
    """
    财联社数据源
    
    抓取财联社7x24小时电报
    """
    
    source = "cls"
    name = "财联社"
    
    # 财联社API
    TELEGRAPH_API = "https://www.cls.cn/api/telegraph"
    
    def fetch_raw(self, limit: int = 20, **kwargs) -> List[RawData]:
        """
        获取财联社电报数据
        
        Args:
            limit: 获取条数
            
        Returns:
            RawData列表
        """
        results = []
        
        try:
            # 方法1: 尝试直接API
            data = self._fetch_via_api(limit)
            if data:
                for item in data:
                    raw_data = RawData(
                        source=self.source,
                        raw=item,
                        url=item.get('url', ''),
                        timestamp=self._parse_time(item.get('time', '')),
                    )
                    results.append(raw_data)
                logger.info(f"通过API获取 {len(results)} 条")
                return results
                
        except Exception as e:
            logger.warning(f"API方式失败: {e}")
        
        try:
            # 方法2: 尝试网页解析
            data = self._fetch_via_web(limit)
            if data:
                for item in data:
                    raw_data = RawData(
                        source=self.source,
                        raw=item,
                        url=item.get('url', ''),
                        timestamp=self._parse_time(item.get('time', '')),
                    )
                    results.append(raw_data)
                logger.info(f"通过网页获取 {len(results)} 条")
                return results
                
        except Exception as e:
            logger.warning(f"网页方式失败: {e}")
        
        return results
    
    def _fetch_via_api(self, limit: int) -> List[Dict]:
        """通过API获取数据"""
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Accept': 'application/json, text/plain, */*',
            'Accept-Language': 'zh-CN,zh;q=0.9',
            'Referer': 'https://www.cls.cn/telegraph',
        }
        
        params = {
            'app': 'CailianpressWeb',
            'os': 'web',
            'sv': '8.4.6',
            'sign': '',
        }
        
        response = requests.get(
            self.TELEGRAPH_API,
            headers=headers,
            params=params,
            timeout=self.timeout,
        )
        response.raise_for_status()
        
        data = response.json()
        if data.get('code') == 200 and 'data' in data:
            items = data['data'].get('roll_data', []) or data['data'].get('telegraph', [])
            return items[:limit]
        
        return []
    
    def _fetch_via_web(self, limit: int) -> List[Dict]:
        """通过网页解析获取数据"""
        url = "https://www.cls.cn/telegraph"
        
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        }
        
        response = requests.get(url, headers=headers, timeout=self.timeout)
        response.raise_for_status()
        
        html = response.text
        
        # 尝试从HTML中提取JSON数据
        patterns = [
            r'window\.__INITIAL_STATE__\s*=\s*({.+?});</script>',
            r'window\.__DATA__\s*=\s*({.+?});</script>',
            r'window\.__SSR_HYDRATED_DATA__\s*=\s*({.+?});</script>',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, html, re.DOTALL)
            if match:
                try:
                    json_str = match.group(1)
                    data = json.loads(json_str)
                    
                    # 尝试找到电报数据
                    if 'telegraph' in data:
                        return data['telegraph'][:limit]
                    if 'rollData' in data:
                        return data['rollData'][:limit]
                    if 'data' in data and 'roll_data' in data['data']:
                        return data['data']['roll_data'][:limit]
                        
                except json.JSONDecodeError:
                    continue
        
        return []
    
    def _parse_time(self, time_str: str) -> datetime:
        """解析时间字符串"""
        if not time_str:
            return datetime.now()
        
        formats = [
            '%Y-%m-%d %H:%M:%S',
            '%Y-%m-%d %H:%M',
            '%H:%M',
        ]
        
        for fmt in formats:
            try:
                return datetime.strptime(time_str, fmt)
            except ValueError:
                continue
        
        return datetime.now()
