"""
盘前推理规则引擎 — 从 heartbeat_tasks.py 提取

基于关键词匹配的盘前推断规则。
每条规则: (关键词列表, 关联股票, 预测, 原因, 置信度)
"""
from typing import List, Dict


# 推理规则定义（保持与原代码完全一致的逻辑和顺序）
INFERENCE_RULES: List[Dict] = [
    {
        'keywords': ['机器人', 'Optimus', '马拉松'],
        'stock': '中大力德',
        'prediction': '可能受资金关注',
        'reason': '机器人马拉松+Optimus预热',
        'confidence': '中',
    },
    {
        'keywords': ['H20', '芯片管制', '光模块'],
        'stock': '中科曙光/拓维信息',
        'prediction': '走势分化',
        'reason': 'H20管制利空vs国产替代利好',
        'confidence': '中',
    },
    {
        'keywords': ['碳酸锂', '锂电池', '锂矿'],
        'stock': '西藏矿业',
        'prediction': '可能延续强势',
        'reason': '锂矿政策利好+昨日涨停',
        'confidence': '中高',
    },
    {
        'keywords': ['稀土', '出口管制'],
        'stock': '北方稀土',
        'prediction': '可能反弹',
        'reason': '稀土出口管制政策利好',
        'confidence': '中',
    },
]


def generate_inferences(news_list: List[Dict]) -> List[Dict]:
    """
    基于新闻列表生成盘前推断
    
    Args:
        news_list: [{'title': str, 'impact_score': int, ...}, ...]
    
    Returns:
        [{'stock': str, 'prediction': str, 'reason': str, 'confidence': str}, ...]
        已去重
    """
    inferences = []
    
    for news in news_list:
        title = news.get('title', '')
        if not title:
            continue
        
        for rule in INFERENCE_RULES:
            if any(k in title for k in rule['keywords']):
                inferences.append({
                    'stock': rule['stock'],
                    'prediction': rule['prediction'],
                    'reason': rule['reason'],
                    'confidence': rule['confidence'],
                })
                break  # 每条新闻只匹配第一条规则
    
    # 去重（按stock名）
    seen = set()
    unique = []
    for inf in inferences:
        key = inf['stock']
        if key not in seen:
            seen.add(key)
            unique.append(inf)
    
    return unique
