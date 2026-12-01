"""
新闻推送配置 - 多群推送支持

支持推送到多个飞书群/私聊
"""

import re
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass
from enum import Enum


# 高影响股价的关键词（用于判断新闻是否可能高影响股价）
HIGH_IMPACT_KEYWORDS = [
    # 政策类
    '降准', '降息', '加息', '央行', '证监会', '银保监会', '国务院',
    '政策', '新规', '改革', '放开', '限制', '监管', '处罚',
    # 业绩类
    '业绩', '财报', '年报', '季报', '预增', '预减', '亏损', '盈利',
    '净利润', '营收', '增长', '下滑', '暴增', '暴跌',
    # 重大事件
    '重组', '并购', '收购', '合并', '分拆', '借壳', '上市', '退市',
    '停牌', '复牌', '解禁', '增持', '减持', '回购', '分红',
    # 行业热点
    'AI', '人工智能', '算力', '芯片', '半导体', '新能源', '光伏',
    '锂电池', '固态电池', '储能', '机器人', '自动驾驶',
    # 市场异动
    '涨停', '跌停', '异动', '拉升', '跳水', '崩盘', '暴涨', '暴跌',
    '创历史新高', '创历史新低', '突破', '跌破',
]

# 低质量新闻关键词（降低优先级）
LOW_QUALITY_KEYWORDS = [
    '调研', '接待', '参观', '交流', '座谈', '会议', '活动',
    '荣誉', '奖项', '排名', '榜单', '评选',
    '社会责任', '公益', '捐赠', '环保',
]

# 股票/板块相关关键词（用于判断新闻是否涉及股市机会）
STOCK_RELATED_KEYWORDS = [
    # 板块概念
    'AI', '人工智能', '算力', '芯片', '半导体', '光刻胶', '光刻机',
    '新能源', '光伏', '锂电池', '固态电池', '储能', '氢能源',
    '机器人', '人形机器人', '减速器', '电机',
    '自动驾驶', '车联网', '激光雷达',
    '稀土', '有色', '铜', '铝', '镍', '钴', '锂',
    '钢铁', '煤炭', '石油', '化工', '化纤',
    '医药', '创新药', 'CXO', '医疗器械',
    '房地产', '基建', '建材', '水泥',
    '银行', '保险', '证券', '金融科技',
    '消费', '白酒', '食品饮料', '家电',
    '军工', '航天', '卫星', '无人机',
    '游戏', '传媒', '影视', '短剧',
    '跨境电商', '出口', '外贸',
    # 市场相关
    'A股', '港股', '美股', '大盘', '指数', '创业板', '科创板',
    '涨停', '跌停', '涨停潮', '连板', '炸板',
    '板块', '概念股', '龙头股', '强势股',
    '主力资金', '北向资金', '外资', '机构',
    '放量', '缩量', '突破', '企稳', '反弹',
    # 政策相关
    '供给侧改革', '双碳', '碳中和', '碳达峰',
    '新质生产力', '数字经济', '数据要素',
    '国产替代', '自主可控', '信创',
]


def is_stock_related_news(title: str, content: str = '') -> bool:
    """
    判断新闻是否涉及股票/板块机会
    
    用于发现股票池外的建仓机会
    """
    text = f"{title} {content}".lower()
    
    for keyword in STOCK_RELATED_KEYWORDS:
        if keyword.lower() in text:
            return True
    
    return False


def is_high_impact_news(title: str, content: str = '') -> bool:
    """
    判断新闻是否可能高影响股价
    
    规则：
    1. 包含高影响关键词 → 高影响
    2. 只包含低质量关键词 → 低影响
    3. 都不包含 → 中等影响（默认通过）
    """
    text = f"{title} {content}".lower()
    
    # 检查高影响关键词
    for keyword in HIGH_IMPACT_KEYWORDS:
        if keyword.lower() in text:
            return True
    
    # 检查是否只有低质量关键词
    has_low_quality = False
    for keyword in LOW_QUALITY_KEYWORDS:
        if keyword.lower() in text:
            has_low_quality = True
            break
    
    # 如果只包含低质量关键词，认为是低影响
    if has_low_quality:
        return False
    
    # 默认中等影响，允许通过
    return True


class PushTargetType(Enum):
    """推送目标类型"""
    PRIVATE = "private"      # 私聊
    GROUP = "group"          # 群聊


@dataclass
class PushTarget:
    """推送目标配置"""
    target_id: str           # 用户ID或群ID
    target_type: PushTargetType
    name: str                # 显示名称
    min_impact: int = 70     # 最小影响力分数才推送
    stock_only: bool = False # 是否只推送股票相关新闻


def get_push_targets(impact_score: int, has_stock_match: bool = False) -> List[PushTarget]:
    """
    获取符合条件的推送目标
    
    从数据库读取飞书群组配置，无硬编码
    
    Args:
        impact_score: 新闻影响力分数
        has_stock_match: 是否匹配股票池
    
    Returns:
        符合条件的推送目标列表
    """
    import sys
    sys.path.insert(0, r'.')
    from core.database import get_feishu_groups
    
    targets = []
    groups = get_feishu_groups(active_only=True)
    
    for group in groups:
        # 检查该群组是否接收 news 类型推送
        push_types = group.get('push_types', ['alert', 'summary', 'news'])
        if 'news' not in push_types:
            continue
        
        # 从数据库配置读取 min_impact，默认60
        min_impact = group.get('min_impact', 60)
        
        # 检查影响力分数
        if impact_score < min_impact:
            continue
        
        target = PushTarget(
            target_id=group.get('chat_id') or group['group_key'],
            target_type=PushTargetType.GROUP,
            name=group['name'],
            min_impact=min_impact,
            stock_only=False
        )
        targets.append(target)
    
    return targets


def format_group_message(news: dict) -> str:
    """格式化群聊推送消息"""
    impact = news.get('impact_score', 0)
    
    # 影响力等级
    if impact >= 80:
        level = "🚨 重大"
    elif impact >= 70:
        level = "⚠️ 重要"
    elif impact >= 60:
        level = "📢 关注"
    else:
        level = "ℹ️ 一般"
    
    # 相关股票
    stocks = news.get('related_stocks', [])
    stock_text = ""
    if stocks:
        stock_text = f"\n📈 相关: {', '.join(stocks)}"
    
    message = f"""{level} 财经快讯 {news.get('time', '')}
━━━━━━━━━━━━━━━━━━━━━
{news.get('title', '')}

{news.get('summary', '')[:100]}...{stock_text}
━━━━━━━━━━━━━━━━━━━━━
来源: {news.get('source', '未知')} | 影响力: {impact}/100"""
    
    return message
