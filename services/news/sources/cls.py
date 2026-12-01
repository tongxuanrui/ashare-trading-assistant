"""
财联社数据源

只负责获取原始数据，不做任何清洗
"""

import json
import re
from typing import List

from services.news.sources.base import DataSource, RawData, register_source


@register_source
class CaiLianSheSource(DataSource):
    """
    财联社电报数据源
    
    获取原始HTML/JSON，不做解析
    """
    
    name = "财联社电报"
    source = "cls"
    
    TELEGRAPH_URL = "https://www.cls.cn/telegraph"
    
    def fetch_raw(self, **kwargs) -> List[RawData]:
        """获取原始页面数据"""
        results = []
        
        try:
            # 获取页面
            response = self._request('GET', self.TELEGRAPH_URL)
            response.raise_for_status()
            html = response.text
            
            # 尝试提取嵌入的JSON数据
            json_data = self._extract_json_from_html(html)
            
            if json_data:
                # 找到电报列表
                telegraph_list = self._find_telegraph_list(json_data)
                
                for item in telegraph_list:
                    results.append(self._create_raw(
                        raw_data=item,
                        url=self.TELEGRAPH_URL,
                        status_code=response.status_code,
                    ))
            else:
                # 如果没有JSON，返回原始HTML
                results.append(self._create_raw(
                    raw_data={'html': html},
                    url=self.TELEGRAPH_URL,
                    status_code=response.status_code,
                ))
            
        except Exception as e:
            self.logger.error(f"获取失败: {e}")
            results.append(self._create_error(str(e), self.TELEGRAPH_URL))
        
        return results
    
    def _extract_json_from_html(self, html: str) -> dict:
        """从HTML中提取嵌入的JSON数据"""
        patterns = [
            r'window\.__INITIAL_STATE__\s*=\s*({.+?});',
            r'window\.__DATA__\s*=\s*({.+?});',
            r'window\.__SSR_HYDRATED_DATA__\s*=\s*({.+?});',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, html, re.DOTALL)
            if match:
                try:
                    return json.loads(match.group(1))
                except json.JSONDecodeError:
                    continue
        
        return {}
    
    def _find_telegraph_list(self, data: dict) -> List[dict]:
        """在JSON数据中查找电报列表"""
        # 可能的键名路径
        paths = [
            ['telegraph', 'list'],
            ['telegraph', 'data', 'list'],
            ['data', 'telegraph', 'list'],
            ['data', 'list'],
            ['list'],
            ['telegraph'],
        ]
        
        for path in paths:
            current = data
            for key in path:
                if isinstance(current, dict) and key in current:
                    current = current[key]
                else:
                    break
            else:
                if isinstance(current, list):
                    return current
        
        # 如果没找到，返回整个数据（让cleaner处理）
        return [data] if data else []
