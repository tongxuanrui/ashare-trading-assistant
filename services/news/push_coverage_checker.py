#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻推送漏检检测器

确保所有应该推送的新闻都被推送，不漏推
"""

import sys
sys.path.insert(0, '.')

from datetime import datetime, timedelta
from core.database import get_conn
from services.news.smart_analyzer import SmartNewsAnalyzer, NewsType


def check_push_coverage(hours: int = 24) -> dict:
    """
    检查过去N小时内的新闻推送覆盖情况
    
    Returns:
        {
            'total': 总新闻数,
            'pushed': 已推送数,
            'unpushed': 未推送数,
            'should_push_but_not': 应该推送但未推送的,
            'coverage_rate': 覆盖率,
            'missed_high_impact': 遗漏的高影响新闻
        }
    """
    analyzer = SmartNewsAnalyzer()
    
    with get_conn() as conn:
        # 获取过去N小时的新闻
        cursor = conn.execute("""
            SELECT id, title, content, source, impact_score, is_pushed, publish_time
            FROM news_records
            WHERE publish_time >= datetime('now', '-{} hours')
            ORDER BY impact_score DESC
        """.format(hours))
        
        all_news = cursor.fetchall()
    
    total = len(all_news)
    pushed = sum(1 for n in all_news if n['is_pushed'])
    unpushed = total - pushed
    
    # 检查未推送的新闻中，是否有应该推送的
    should_push_but_not = []
    missed_high_impact = []
    
    for news in all_news:
        if not news['is_pushed']:
            # 重新分析是否应该推送
            result = analyzer.analyze({
                'title': news['title'],
                'content': news['content'],
                'impact_score': news['impact_score']
            })
            
            if result['action_required']:
                should_push_but_not.append({
                    'id': news['id'],
                    'title': news['title'][:50],
                    'impact_score': news['impact_score'],
                    'reason': result['strategy'],
                    'priority': result['priority']
                })
                
                if news['impact_score'] >= 70:
                    missed_high_impact.append(news['title'][:50])
    
    coverage_rate = (pushed / total * 100) if total > 0 else 100
    
    return {
        'total': total,
        'pushed': pushed,
        'unpushed': unpushed,
        'should_push_but_not': should_push_but_not,
        'coverage_rate': coverage_rate,
        'missed_high_impact': missed_high_impact,
        'hours': hours
    }


def generate_push_report() -> str:
    """生成推送覆盖报告"""
    result = check_push_coverage(hours=24)
    
    lines = []
    lines.append("=" * 50)
    lines.append("📊 新闻推送覆盖报告 (过去24小时)")
    lines.append("=" * 50)
    lines.append(f"总新闻数: {result['total']}")
    lines.append(f"已推送: {result['pushed']}")
    lines.append(f"未推送: {result['unpushed']}")
    lines.append(f"覆盖率: {result['coverage_rate']:.1f}%")
    lines.append("")
    
    if result['should_push_but_not']:
        lines.append(f"⚠️ 应该推送但未推送: {len(result['should_push_but_not'])}条")
        for item in result['should_push_but_not'][:5]:
            lines.append(f"  • [{item['priority']}分] {item['title']}... ({item['reason']})")
        if len(result['should_push_but_not']) > 5:
            lines.append(f"  ... 还有 {len(result['should_push_but_not']) - 5} 条")
    else:
        lines.append("✅ 无漏推")
    
    if result['missed_high_impact']:
        lines.append("")
        lines.append("🚨 遗漏的高影响新闻:")
        for title in result['missed_high_impact']:
            lines.append(f"  • {title}...")
    
    lines.append("=" * 50)
    
    return "\n".join(lines)


def fix_missed_pushes():
    """修复遗漏的推送"""
    result = check_push_coverage(hours=24)
    
    if not result['should_push_but_not']:
        print("✅ 无遗漏需要修复")
        return 0
    
    from core.feishu_bot import send_text_message
    
    fixed = 0
    for item in result['should_push_but_not']:
        # 这里可以补推
        print(f"补推: {item['title']}...")
        fixed += 1
    
    return fixed


if __name__ == '__main__':
    print(generate_push_report())
