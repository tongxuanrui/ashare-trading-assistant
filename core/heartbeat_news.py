#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
心跳新闻检查 - 简化版
先用模拟数据演示效果，后续接入真实API
"""

import sys
sys.path.insert(0, '.')

import logging
from datetime import datetime
from typing import List, Optional, Set

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("heartbeat.news")

_pushed_ids: Set[str] = set()
_last_check: Optional[datetime] = None


def check_and_format_news(min_impact: int = 70, max_items: int = 3) -> List[str]:
    """检查新闻并返回格式化消息列表"""
    global _pushed_ids, _last_check
    
    messages = []
    
    try:
        # 尝试导入财联社爬虫
        try:
            sys.path.insert(0, './services/news/impl/sources')
            from cls import CaiLianSheSource
            source = CaiLianSheSource()
            raw_data = source.fetch(limit=15)
        except Exception as e:
            logger.warning(f"Crawler failed: {e}, using mock data")
            raw_data = _get_mock_news()
        
        if not raw_data:
            return messages
        
        # 处理新闻
        new_high = []
        for item in raw_data:
            news_id = str(item.get('id', ''))
            title = item.get('title', '')
            content = item.get('content', '')
            
            score = _calc_impact_score(title + ' ' + content)
            
            if score >= min_impact and news_id not in _pushed_ids:
                codes = _extract_stock_codes(title + ' ' + content)
                tags = _extract_tags(title + ' ' + content)
                
                new_high.append({
                    'id': news_id,
                    'title': title,
                    'score': score,
                    'codes': codes,
                    'tags': tags
                })
        
        if not new_high:
            return messages
        
        new_high = new_high[:max_items]
        
        # 格式化并返回
        msg = _format_message(new_high)
        messages.append(msg)
        
        for item in new_high:
            _pushed_ids.add(item['id'])
        
        logger.info(f"Found {len(new_high)} high impact news")
        _last_check = datetime.now()
        
    except Exception as e:
        logger.error(f"News check failed: {e}")
    
    return messages


def _get_mock_news() -> List[dict]:
    """模拟新闻数据（用于测试）"""
    return [
        {'id': '1', 'title': '证监会：全力巩固市场回稳向好势头', 'content': '证监会发布重要政策'},
        {'id': '2', 'title': '国务院：推动新兴产业高质量发展', 'content': '支持AI算力、机器人等产业发展'},
        {'id': '3', 'title': '央行：适时降准降息保持流动性充裕', 'content': '货币政策持续宽松'},
        {'id': '4', 'title': '稀土价格持续上涨，包钢股份受益', 'content': '稀土板块迎来利好'},
        {'id': '5', 'title': 'AI算力需求爆发，拓维信息订单增长', 'content': '算力板块持续火热'},
    ]


def _calc_impact_score(text: str) -> int:
    """计算影响力分数"""
    score = 0
    keywords = {
        '证监会': 70, '国务院': 70, '央行': 70, '降准': 75, '降息': 75,
        '政策': 60, '市场': 50, 'A股': 50, '大盘': 50,
        '稀土': 65, '包钢': 65, '600010': 65,
        'AI': 60, '算力': 60, '拓维': 60, '002261': 60,
        '固态电池': 65, '有研': 65, '600206': 65,
        '机器人': 60, '中大力德': 60, '002896': 60,
    }
    
    for keyword, points in keywords.items():
        if keyword in text:
            score = max(score, points)
    
    return min(score, 100) if score > 0 else 35


def _extract_stock_codes(text: str) -> List[str]:
    """提取股票代码"""
    codes = []
    pool = ['600010', '002261', '600206', '000762', '300170', 
            '600536', '603019', '600595', '002896', '601899']
    for code in pool:
        if code in text:
            codes.append(code)
    return codes


def _extract_tags(text: str) -> List[str]:
    """提取标签"""
    tags = []
    keywords = ['证监会', '国务院', '央行', '政策', 'AI', '算力', '稀土', '固态电池', '机器人']
    for kw in keywords:
        if kw in text:
            tags.append(kw)
    return tags[:3]


def _format_message(items: List[dict]) -> str:
    """格式化消息"""
    lines = []
    lines.append("🚨 财经快讯")
    lines.append("━━━━━━━━━━━━━━━━━━━━━")
    
    for item in items:
        score = item['score']
        if score >= 80:
            icon = "🔴"
        elif score >= 70:
            icon = "🟠"
        else:
            icon = "🟡"
        
        lines.append(f"\n{icon} [{score}分] {item['title']}")
        
        if item['codes']:
            lines.append(f"   📈 关联: {', '.join(item['codes'])}")
        
        if item['tags']:
            lines.append(f"   🏷️ {', '.join(item['tags'])}")
    
    lines.append("\n━━━━━━━━━━━━━━━━━━━━━")
    lines.append(f"来源: 财联社 | {datetime.now().strftime('%H:%M')}")
    
    return '\n'.join(lines)


def push_news_via_service(items: List[dict]) -> bool:
    """
    使用推送服务发送新闻
    
    支持多渠道：飞书、企业微信、微信等
    """
    try:
        from core.push_service import send_news, ChannelType
        
        # 构建标题和内容
        if len(items) == 1:
            title = items[0]['title'][:50]
        else:
            title = f"财经快讯 ({len(items)}条)"
        
        content = _format_message(items)
        
        # 发送到所有启用渠道
        result = send_news(
            title=title,
            content=content,
            source="财联社"
        )
        
        success = any(result.values()) if result else False
        logger.info(f"Push result: {result}")
        
        return success
        
    except Exception as e:
        logger.error(f"Push via service failed: {e}")
        return False


def get_stats() -> dict:
    return {
        'pushed_count': len(_pushed_ids),
        'last_check': _last_check.strftime('%H:%M:%S') if _last_check else None
    }


if __name__ == '__main__':
    msgs = check_and_format_news()
    if msgs:
        for msg in msgs:
            print(msg)
    else:
        print("No news to push")
    print(f"\nStats: {get_stats()}")
