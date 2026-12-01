"""
新闻→板块分析桥接层

将新闻采集结果自动分析板块影响，写入 news_sector_impact 表。
解决"有数据无洞察"的问题。

流程: 新闻采集 → 关键词匹配板块 → 计算影响 → 写入DB
"""

import logging
from typing import Dict, List, Optional
from datetime import datetime

from core.database import get_conn

logger = logging.getLogger('news.sector_bridge')


# 板块关键词映射（与 premarket_inference.py 互补）
SECTOR_KEYWORDS = {
    'AI算力': ['AI', '算力', 'GPU', '芯片管制', 'H20', '光模块', '英伟达', '大模型', 'ChatGPT', 'deepseek', '数据中心', '服务器', 'CPO'],
    '机器人': ['机器人', 'Optimus', '人形机器人', '伺服', '减速器', '特斯拉Bot', 'Figure', '具身智能'],
    '固态电池': ['固态电池', '固态电解质', '硫化物', '宁德时代固态', '凝聚态', '钠电池', '锂电池', '碳酸锂'],
    '低空经济': ['低空经济', 'eVTOL', '无人机', '飞行汽车', '空管', '亿航', '低空'],
    '稀土': ['稀土', '出口管制', '北方稀土', '包钢', '轻稀土', '重稀土', '永磁'],
    '半导体': ['芯片', '光刻', 'EDA', '先进封装', 'HBM', '台积电', '中芯国际', '晶圆', '存储芯片'],
    '新能源': ['光伏', '风电', '储能', '锂电', '碳酸锂', '新能源车', '宁德时代', '比亚迪', '充电桩'],
    '消费电子': ['苹果', '华为', '小米', '折叠屏', 'MR', 'Vision Pro', '手机', '消费电子'],
    '医药': ['创新药', 'CXO', '减肥药', 'GLP-1', '医疗器械', '中药', '疫苗', '生物医药'],
    '金融': ['券商', '银行', '保险', '降息', '降准', 'LPR', '社融', 'MLF', '央行'],
    '军工': ['军工', '国防', '导弹', '战机', '舰船', '军贸', '航天'],
    '有色金属': ['铜', '铝', '黄金', '白银', '锌', '镍', '有色', '大宗商品', '贵金属'],
    '石油化工': ['石油', '原油', 'OPEC', '炼化', '乙烯', 'PX', '化工'],
    '房地产': ['房地产', '楼市', '房贷', '限购', '城中村', '保障房', '开发商'],
    '电力': ['电力', '电网', '特高压', '火电', '水电', '核电', '绿电', '虚拟电厂'],
}


def match_sectors(title: str, content: str = '') -> List[Dict]:
    """
    根据新闻标题和内容匹配影响的板块
    
    Returns:
        [{'sector': str, 'match_count': int, 'matched_keywords': [str]}, ...]
    """
    text = (title + ' ' + (content or '')).lower()
    matches = []
    
    for sector, keywords in SECTOR_KEYWORDS.items():
        matched = [k for k in keywords if k.lower() in text]
        if matched:
            matches.append({
                'sector': sector,
                'match_count': len(matched),
                'matched_keywords': matched,
            })
    
    matches.sort(key=lambda x: -x['match_count'])
    return matches


def calculate_sector_impact(sector: str, news_sentiment: str, 
                             impact_score: int) -> Dict:
    """
    计算新闻对板块的影响方向和强度
    
    Returns:
        {
            'direction': 'up'|'down'|'neutral',
            'strength': float,  # 0-1
            'confidence': float, # 0-1
        }
    """
    # 基础强度 = 新闻影响力 / 100
    strength = min(impact_score / 100, 1.0)
    
    # 方向判断
    direction = 'neutral'
    if news_sentiment == 'positive':
        direction = 'up'
    elif news_sentiment == 'negative':
        direction = 'down'
    
    # 置信度 = 匹配关键词数 + 影响力加权
    confidence = min(strength * 0.8, 0.9)
    
    return {
        'direction': direction,
        'strength': round(strength, 2),
        'confidence': round(confidence, 2),
    }


def analyze_and_store_news_batch(news_items: List[Dict]) -> Dict:
    """
    批量分析新闻板块影响并存入数据库
    
    Args:
        news_items: [{'id': int, 'title': str, 'content': str, 
                       'impact_score': int, 'sentiment': str}, ...]
    
    Returns:
        {'analyzed': int, 'impacts_stored': int, 'errors': int}
    """
    analyzed = 0
    stored = 0
    errors = 0
    
    with get_conn() as conn:
        for news in news_items:
            try:
                news_id = news.get('id')
                title = news.get('title', '')
                content = news.get('content', '')
                sentiment = news.get('sentiment', 'neutral') or 'neutral'
                impact_score = news.get('impact_score', 0) or 0
                
                # 跳过低影响新闻
                if impact_score < 40:
                    continue
                
                # 匹配板块
                sector_matches = match_sectors(title, content)
                if not sector_matches:
                    # 标记为已分析但无板块匹配，避免重复检查
                    conn.execute(
                        "UPDATE news_records SET analyzed=1, analysis_content='no_sector_match' WHERE id=?",
                        (news_id,)
                    )
                    continue
                
                analyzed += 1
                
                # 对每个匹配的板块计算影响
                for match in sector_matches[:3]:  # 最多3个板块
                    impact = calculate_sector_impact(
                        match['sector'], sentiment, impact_score
                    )
                    
                    # 写入 news_sector_impact
                    conn.execute(
                        """INSERT INTO news_sector_impact 
                           (news_id, sector_name, time_frame, sector_change, 
                            leading_stock, leading_change, correlation_score)
                           VALUES (?, ?, '1d', ?, NULL, NULL, ?)""",
                        (
                            news_id,
                            match['sector'],
                            impact['strength'] if impact['direction'] == 'up' else -impact['strength'],
                            impact['confidence'],
                        )
                    )
                    stored += 1
                
                # 更新 news_records 分析状态
                analysis_content = f"影响板块: {', '.join(m['sector'] for m in sector_matches[:3])}"
                conn.execute(
                    "UPDATE news_records SET analyzed=1, analysis_content=? WHERE id=?",
                    (analysis_content, news_id)
                )
                
            except Exception as e:
                logger.error(f"分析新闻 {news.get('id')} 失败: {e}")
                errors += 1
    
    conn.commit()
    
    return {
        'analyzed': analyzed,
        'impacts_stored': stored,
        'errors': errors,
    }


def get_sector_news_impact(sector_name: str, hours: int = 24) -> Dict:
    """
    获取某板块最近的新闻影响汇总
    
    Returns:
        {
            'sector': str,
            'positive_count': int,
            'negative_count': int,
            'avg_impact': float,
            'latest_news': [...],
        }
    """
    with get_conn() as conn:
        # 最近影响
        rows = conn.execute(
            """SELECT nsi.*, nr.title, nr.impact_score, nr.sentiment
               FROM news_sector_impact nsi
               JOIN news_records nr ON nsi.news_id = nr.id
               WHERE nsi.sector_name = ?
               ORDER BY nr.publish_time DESC
               LIMIT 20""",
            (sector_name,)
        ).fetchall()
    
    if not rows:
        return {
            'sector': sector_name,
            'positive_count': 0,
            'negative_count': 0,
            'avg_impact': 0,
            'latest_news': [],
        }
    
    impacts = [r['sector_change'] or 0 for r in rows]
    avg_impact = sum(impacts) / len(impacts) if impacts else 0
    
    return {
        'sector': sector_name,
        'positive_count': sum(1 for i in impacts if i > 0),
        'negative_count': sum(1 for i in impacts if i < 0),
        'avg_impact': round(avg_impact, 3),
        'latest_news': [
            {'title': r['title'][:60], 'impact': r['sector_change']}
            for r in rows[:5]
        ],
    }


def run_news_sector_analysis() -> Dict:
    """
    执行一次完整的新闻→板块分析
    处理所有未分析的新闻（analyzed=0 且有足够影响力）
    
    可在心跳中调用，或手动触发
    """
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT id, title, content, impact_score, sentiment
               FROM news_records
               WHERE (analyzed = 0 OR analysis_content IS NULL OR analysis_content = '')
                 AND (analysis_content IS NULL OR analysis_content != 'no_sector_match')
                 AND impact_score >= 40
                 AND impact_score >= 40
               ORDER BY publish_time DESC
               LIMIT 100"""
        ).fetchall()
    
    if not rows:
        return {'analyzed': 0, 'impacts_stored': 0, 'message': '无待分析新闻'}
    
    news_items = [dict(r) for r in rows]
    result = analyze_and_store_news_batch(news_items)
    result['message'] = f"分析{result['analyzed']}条新闻，写入{result['impacts_stored']}条板块影响"
    
    logger.info(result['message'])
    return result
