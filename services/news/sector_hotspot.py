#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
板块热点检测器

检测新闻中的板块热点，结合行情数据发现机会
"""

import sys
sys.path.insert(0, '.')

import re
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass
from datetime import datetime


# 板块关键词映射
SECTOR_KEYWORDS = {
    'AI算力': ['AI', '人工智能', '算力', '服务器', '数据中心', '智算', '超算'],
    '半导体': ['芯片', '半导体', '光刻胶', '光刻机', '晶圆', '封测', 'EDA'],
    '机器人': ['机器人', '人形机器人', '减速器', '伺服电机', '谐波减速器'],
    '新能源': ['新能源', '光伏', '风电', '储能', '锂电池', '固态电池', '氢能源'],
    '汽车': ['汽车', '新能源汽车', '电动车', '自动驾驶', '智能驾驶', '激光雷达'],
    '稀土有色': ['稀土', '有色', '铜', '铝', '镍', '钴', '锂', '永磁'],
    '周期': ['钢铁', '煤炭', '石油', '化工', '化纤', '水泥', '建材'],
    '医药': ['医药', '创新药', 'CXO', '医疗器械', '生物制药', '疫苗'],
    '金融': ['银行', '保险', '证券', '金融科技', '数字货币'],
    '消费': ['消费', '白酒', '食品饮料', '家电', '零售', '免税'],
    '地产': ['房地产', '地产', '基建', '建材', '水泥', '装配式建筑'],
    '军工': ['军工', '航天', '卫星', '无人机', '船舶', '雷达'],
    '传媒': ['游戏', '传媒', '影视', '短剧', '广告', '出版'],
    '通信': ['通信', '5G', '6G', '光模块', 'CPO', '卫星通信'],
}


@dataclass
class SectorHotspot:
    """板块热点"""
    name: str
    keywords: List[str]
    news_count: int
    avg_impact: float
    latest_news_time: str
    sample_titles: List[str]


def detect_sector_hotspot(news_list: List[Dict]) -> List[SectorHotspot]:
    """
    从新闻列表中检测板块热点
    
    Args:
        news_list: 新闻列表
        
    Returns:
        板块热点列表（按热度排序）
    """
    sector_stats = {}
    
    for news in news_list:
        title = news.get('title', '')
        content = news.get('content', '')
        text = f"{title} {content}"
        impact = news.get('impact_score', 0) or 0
        pub_time = news.get('publish_time', '')
        
        for sector_name, keywords in SECTOR_KEYWORDS.items():
            matched = False
            for kw in keywords:
                if kw.lower() in text.lower():
                    matched = True
                    break
            
            if matched:
                if sector_name not in sector_stats:
                    sector_stats[sector_name] = {
                        'count': 0,
                        'total_impact': 0,
                        'latest_time': pub_time,
                        'titles': []
                    }
                
                sector_stats[sector_name]['count'] += 1
                sector_stats[sector_name]['total_impact'] += impact
                
                # 保留最新的时间
                if pub_time > sector_stats[sector_name]['latest_time']:
                    sector_stats[sector_name]['latest_time'] = pub_time
                
                # 保留前3个标题作为示例
                if len(sector_stats[sector_name]['titles']) < 3:
                    sector_stats[sector_name]['titles'].append(title)
    
    # 构建结果
    hotspots = []
    for name, stats in sector_stats.items():
        if stats['count'] >= 2:  # 至少2条新闻才算热点
            hotspots.append(SectorHotspot(
                name=name,
                keywords=SECTOR_KEYWORDS[name],
                news_count=stats['count'],
                avg_impact=stats['total_impact'] / stats['count'],
                latest_news_time=stats['latest_time'],
                sample_titles=stats['titles']
            ))
    
    # 按新闻数量排序
    hotspots.sort(key=lambda x: x.news_count, reverse=True)
    
    return hotspots


def format_hotspot_alert(hotspots: List[SectorHotspot]) -> Optional[str]:
    """
    格式化板块热点预警
    
    Args:
        hotspots: 板块热点列表
        
    Returns:
        格式化消息或None
    """
    if not hotspots:
        return None
    
    lines = ["🔥 板块热点预警", "━━━━━━━━━━━━━━━━━━━━━"]
    
    for i, h in enumerate(hotspots[:3], 1):
        level = "🚨" if h.news_count >= 5 else "⚠️" if h.news_count >= 3 else "📢"
        lines.append(f"{i}. {level} {h.name}")
        lines.append(f"   相关新闻: {h.news_count}条 | 平均影响力: {h.avg_impact:.0f}")
        lines.append(f"   关键词: {', '.join(h.keywords[:3])}")
        lines.append(f"   示例: {h.sample_titles[0][:30]}...")
        lines.append("")
    
    lines.append("━━━━━━━━━━━━━━━━━━━━━")
    lines.append("💡 建议关注相关板块个股机会")
    
    return "\n".join(lines)


def get_sector_stock_recommendation(sector_name: str) -> List[str]:
    """
    获取板块内的推荐股票（用于选股结合）
    
    实际实现需要查询ths_daily获取板块成分股
    这里先返回空列表，后续集成
    
    Args:
        sector_name: 板块名称
        
    Returns:
        推荐股票代码列表
    """
    # TODO: 集成ths_daily接口获取板块成分股
    # 然后按涨幅/资金流向排序返回前3
    return []


if __name__ == "__main__":
    # 测试
    test_news = [
        {'title': 'AI算力需求爆发，服务器厂商订单大增', 'content': '', 'impact_score': 85, 'publish_time': '2026-04-13 10:00'},
        {'title': '光模块龙头业绩超预期，CPO概念大涨', 'content': '', 'impact_score': 80, 'publish_time': '2026-04-13 10:30'},
        {'title': '新能源政策利好，光伏板块异动', 'content': '', 'impact_score': 75, 'publish_time': '2026-04-13 11:00'},
        {'title': 'AI大模型迭代加速，算力需求持续增长', 'content': '', 'impact_score': 78, 'publish_time': '2026-04-13 11:30'},
    ]
    
    hotspots = detect_sector_hotspot(test_news)
    print(format_hotspot_alert(hotspots))
