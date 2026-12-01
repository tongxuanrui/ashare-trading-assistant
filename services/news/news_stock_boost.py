#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻选股增强模块

在智能选股时，结合当天新闻给股票加分
"""

import sys
sys.path.insert(0, '.')

import sqlite3
from typing import List, Dict, Optional, Tuple
from datetime import datetime, timedelta
from dataclasses import dataclass

from services.news.sector_hotspot import SECTOR_KEYWORDS


@dataclass
class NewsBoost:
    """新闻加分项"""
    code: str
    name: str
    boost_score: int  # 加分值
    reasons: List[str]  # 加分原因
    related_news: List[Dict]  # 相关新闻


def get_today_news_for_stock(code: str, db_path: str = None) -> List[Dict]:
    """
    获取今天与某股票相关的新闻
    
    Args:
        code: 股票代码（6位）
        db_path: 数据库路径（默认使用系统DB_PATH）
        
    Returns:
        相关新闻列表
    """
    if db_path is None:
        import sys
        sys.path.insert(0, '.')
        from core.database import DB_PATH
        db_path = str(DB_PATH)
    
    today = datetime.now().strftime('%Y-%m-%d')
    
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # 查询今天的新闻，检查related_stocks是否包含该代码
        cursor.execute('''
            SELECT id, title, content, impact_score, publish_time
            FROM news_records
            WHERE date(publish_time) = date(?)
            AND (related_stocks LIKE ? OR related_stocks LIKE ?)
            AND impact_score >= 60
            ORDER BY impact_score DESC
        ''', (today, f'%{code}%', f'%{code}.%'))
        
        results = []
        for row in cursor.fetchall():
            results.append({
                'id': row['id'],
                'title': row['title'],
                'content': row['content'],
                'impact_score': row['impact_score'],
                'publish_time': row['publish_time']
            })
        
        conn.close()
        return results
        
    except Exception as e:
        print(f"[NewsBoost] 查询新闻失败: {e}")
        return []


def get_sector_from_name(name: str) -> Optional[str]:
    """
    从股票名称判断所属板块（简化版）
    
    Args:
        name: 股票名称
        
    Returns:
        板块名称或None
    """
    sector_hints = {
        'AI': ['智能', '科技', '软件', '信息'],
        '半导体': ['芯', '微', '电子', '半导体'],
        '机器人': ['机器人', '智能', '自动化'],
        '新能源': ['新能', '光伏', '锂电', '储能', '太阳'],
        '汽车': ['汽车', '车', '驾驶', '新能源'],
        '稀土有色': ['稀土', '有色', '矿', '金', '铜', '铝'],
        '医药': ['药', '医', '生物', '健康'],
        '金融': ['银行', '保险', '证券', '金融'],
        '消费': ['酒', '食品', '饮料', '家电', '零售'],
        '地产': ['地产', '建筑', '建材', '水泥'],
        '军工': ['军工', '航天', '航空', '船舶'],
        '传媒': ['传媒', '影视', '游戏', '广告', '文化'],
    }
    
    for sector, keywords in sector_hints.items():
        for kw in keywords:
            if kw in name:
                return sector
    
    return None


def get_today_sector_hotspots(db_path: str = None) -> Dict[str, int]:
    """
    获取今天的板块热点（从新闻统计）
    
    Args:
        db_path: 数据库路径（默认使用系统DB_PATH）
        
    Returns:
        {板块名: 新闻数量}
    """
    if db_path is None:
        import sys
        sys.path.insert(0, '.')
        from core.database import DB_PATH
        db_path = str(DB_PATH)
    today = datetime.now().strftime('%Y-%m-%d')
    
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT title, content, impact_score
            FROM news_records
            WHERE date(publish_time) = date(?)
            AND impact_score >= 60
        ''', (today,))
        
        sector_counts = {}
        
        for row in cursor.fetchall():
            title, content, impact = row
            text = f"{title} {content}"
            
            for sector, keywords in SECTOR_KEYWORDS.items():
                for kw in keywords:
                    if kw.lower() in text.lower():
                        sector_counts[sector] = sector_counts.get(sector, 0) + 1
                        break
        
        conn.close()
        return sector_counts
        
    except Exception as e:
        print(f"[NewsBoost] 查询板块热点失败: {e}")
        return {}


def calculate_news_boost(code: str, name: str, db_path: str = None) -> NewsBoost:
    """
    计算股票的新闻加分
    
    Args:
        code: 股票代码
        name: 股票名称
        db_path: 数据库路径（默认使用系统DB_PATH）
        
    Returns:
        新闻加分对象
    """
    if db_path is None:
        import sys
        sys.path.insert(0, '.')
        from core.database import DB_PATH
        db_path = str(DB_PATH)
    
    boost_score = 0
    reasons = []
    related_news = []
    
    # 1. 直接相关新闻
    stock_news = get_today_news_for_stock(code, db_path)
    if stock_news:
        # 有直接相关新闻，大幅加分
        high_impact = [n for n in stock_news if n['impact_score'] >= 70]
        if high_impact:
            boost_score += 30
            reasons.append(f"高影响力利好新闻 {len(high_impact)} 条")
        else:
            boost_score += 15
            reasons.append(f"相关利好新闻 {len(stock_news)} 条")
        
        related_news.extend(stock_news)
    
    # 2. 板块热点加分
    sector = get_sector_from_name(name)
    if sector:
        hotspots = get_today_sector_hotspots(db_path)
        if sector in hotspots:
            news_count = hotspots[sector]
            if news_count >= 5:
                boost_score += 20
                reasons.append(f"所属板块[{sector}]今日热点，相关新闻{news_count}条")
            elif news_count >= 3:
                boost_score += 10
                reasons.append(f"所属板块[{sector}]今日活跃，相关新闻{news_count}条")
            elif news_count >= 1:
                boost_score += 5
                reasons.append(f"所属板块[{sector}]有新闻关注")
    
    return NewsBoost(
        code=code,
        name=name,
        boost_score=boost_score,
        reasons=reasons,
        related_news=related_news
    )


def format_news_boost(boost: NewsBoost) -> str:
    """格式化新闻加分信息"""
    if boost.boost_score == 0:
        return ""
    
    lines = [
        f"📰 新闻加分: +{boost.boost_score}分",
        f"   原因: {'; '.join(boost.reasons)}"
    ]
    
    if boost.related_news:
        lines.append("   相关新闻:")
        for news in boost.related_news[:2]:
            lines.append(f"   • {news['title'][:30]}... (影响力{news['impact_score']})")
    
    return "\n".join(lines)


if __name__ == "__main__":
    # 测试
    boost = calculate_news_boost('002261', '拓维信息')
    print(f"股票: {boost.code} {boost.name}")
    print(f"加分: {boost.boost_score}")
    print(f"原因: {boost.reasons}")
    print(format_news_boost(boost))
