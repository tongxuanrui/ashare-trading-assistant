#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys
sys.stdout.reconfigure(encoding='utf-8')

"""
新闻-板块-个股关联分析模块

建立完整的分析链路：
新闻关键词 → 影响板块 → 相关个股 → 操作建议

修复问题：美伊和谈新闻没有关联到石油板块
"""

import os
import sys
import re
import json
import sqlite3
from typing import List, Dict, Tuple, Optional
from dataclasses import dataclass
from datetime import datetime

WORKSPACE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, WORKSPACE)

from core.database import get_conn, DB_PATH


@dataclass
class SectorImpact:
    """板块影响分析"""
    sector_name: str  # 板块名称
    impact_type: str  # 'positive' 利好 / 'negative' 利空 / 'neutral' 中性
    impact_level: str  # 'critical' / 'high' / 'medium' / 'low'
    reasoning: str  # 影响逻辑
    related_keywords: List[str]  # 触发关键词


@dataclass
class StockOpinion:
    """个股操作建议"""
    code: str
    name: str
    action: str  # 'buy' / 'sell' / 'hold' / 'avoid'
    action_cn: str  # 中文操作建议
    reason: str  # 理由
    urgency: str  # 'immediate' / 'today' / 'watch' / 'none'


class NewsSectorAnalyzer:
    """
    新闻-板块关联分析器
    
    核心功能：
    1. 解析新闻内容，识别影响的板块
    2. 根据板块影响，生成个股操作建议
    3. 支持宏观政策、行业政策、公司事件等多维度分析
    4. 增加国家/地区过滤，避免误关联
    """
    
    # ========== 国家/地区过滤规则 ==========
    # 用于排除非中国市场的干扰
    EXCLUDE_PATTERNS = {
        '日本': ['日本', '日本央行', '日央行', '日本经济', '东京', '日经', '日元'],
        '美国': ['美联储', '美联储', 'FED', '鲍威尔', '美国央行', '美国CPI', '美国GDP', '美国就业'],
        '欧洲': ['欧央行', '欧洲央行', '欧盟', '欧元区', '欧洲经济', '欧元'],
        '英国': ['英国央行', '英格兰银行', '英镑'],
    }
    
    # 中国特有标识（用于确认是中国相关新闻）
    CHINA_IDENTIFIERS = [
        '中国', '央行', '证监会', '银保监会', '发改委', '财政部', '国务院',
        'A股', '沪深', '上证', '深证', '创业板', '科创板', '北交所',
        '人民银行', '中国央行', '国内', '我国', '全国', '本土'
    ]
    
    # ========== 板块关键词映射 ==========
    SECTOR_KEYWORDS = {
        # 能源板块
        '石油': {
            'keywords': ['石油', '原油', '油价', 'OPEC', '伊朗', '沙特', '和谈', '制裁', 
                        '能源', '原油供应', '石油出口', '美伊', '中东', '特朗普 石油',
                        '能源部长', '石油产量', '原油库存'],
            'stocks': ['601857.SH', '600028.SH', '600256.SH', '601808.SH', '600583.SH'],
            'stock_names': ['中国石油', '中国石化', '广汇能源', '中海油服', '海油工程']
        },
        '煤炭': {
            'keywords': ['煤炭', '煤价', '动力煤', '焦煤', '煤矿', '煤炭供应'],
            'stocks': ['601088.SH', '601225.SH', '600188.SH', '601699.SH'],
            'stock_names': ['中国神华', '陕西煤业', '兖矿能源', '潞安环能']
        },
        '新能源': {
            'keywords': ['新能源', '光伏', '风电', '储能', '锂电池', '氢能', '清洁能源'],
            'stocks': ['601012.SH', '300274.SZ', '002594.SZ', '300750.SZ'],
            'stock_names': ['隆基绿能', '阳光电源', '比亚迪', '宁德时代']
        },
        
        # 科技板块
        'AI算力': {
            'keywords': ['AI', '人工智能', '算力', '大模型', 'ChatGPT', '华为算力',
                        '数据中心', '服务器', 'GPU', '芯片算力', '智算中心'],
            'stocks': ['002261.SZ', '603019.SH', '000938.SZ', '600536.SH'],
            'stock_names': ['拓维信息', '中科曙光', '中科曙光', '中国软件']
        },
        '半导体': {
            'keywords': ['芯片', '半导体', '集成电路', '光刻机', '晶圆', '国产芯片',
                        '芯片制裁', '芯片法案', '半导体设备'],
            'stocks': ['688981.SH', '603501.SH', '002371.SZ', '600584.SH'],
            'stock_names': ['中芯国际', '韦尔股份', '北方华创', '长电科技']
        },
        '机器人': {
            'keywords': ['机器人', '人形机器人', '工业机器人', '减速器', '伺服电机',
                        '机器人产业', '具身智能', '特斯拉机器人'],
            'stocks': ['002896.SZ', '002527.SZ', '300124.SZ', '603677.SH'],
            'stock_names': ['中大力德', '新时达', '汇川技术', '奇精机械']
        },
        
        # 有色/资源
        '稀土': {
            'keywords': ['稀土', '稀土永磁', '稀土价格', '稀土出口', '稀土管控'],
            'stocks': ['600111.SH', '600549.SH', '000831.SZ'],
            'stock_names': ['北方稀土', '厦门钨业', '中国稀土']
        },
        '有色': {
            'keywords': ['有色', '铜', '铝', '锌', '镍', '贵金属', '黄金', '白银',
                        '铜价', '铝价', '大宗商品', 'LME', '金属价格'],
            'stocks': ['601899.SH', '600362.SH', '000878.SZ', '601600.SH'],
            'stock_names': ['紫金矿业', '江西铜业', '云南铜业', '中国铝业']
        },
        '锂矿': {
            'keywords': ['锂', '锂矿', '碳酸锂', '氢氧化锂', '锂价', '盐湖提锂'],
            'stocks': ['000762.SZ', '002460.SZ', '002466.SZ'],
            'stock_names': ['西藏矿业', '赣锋锂业', '天齐锂业']
        },
        
        # 金融地产
        '银行': {
            'keywords': ['银行', '降准', '降息', 'LPR', '存款利率', '信贷',
                        '央行', '货币政策', 'MLF', '逆回购'],
            'stocks': ['601398.SH', '601288.SH', '601939.SH', '600036.SH'],
            'stock_names': ['工商银行', '农业银行', '建设银行', '招商银行']
        },
        '地产': {
            'keywords': ['房地产', '楼市', '房价', '房企', '限购', '房贷利率',
                        '保交楼', '地产政策', '住建部'],
            'stocks': ['000002.SZ', '600048.SH', '001979.SZ'],
            'stock_names': ['万科A', '保利发展', '招商蛇口']
        },
        
        # 消费
        '汽车': {
            'keywords': ['汽车', '新能源车', '汽车销量', '汽车下乡', '以旧换新',
                        '车企', '自动驾驶', '智能网联'],
            'stocks': ['002594.SZ', '601127.SH', '600104.SH', '000625.SZ'],
            'stock_names': ['比亚迪', '赛力斯', '上汽集团', '长安汽车']
        },
        
        # 医药
        '医药': {
            'keywords': ['医药', '药品', '医保', '集采', '创新药', '医疗器械',
                        'CXO', '生物制药', '疫苗'],
            'stocks': ['600276.SH', '000538.SZ', '603259.SH', '300760.SZ'],
            'stock_names': ['恒瑞医药', '云南白药', '药明康德', '迈瑞医疗']
        },
        
        # 军工
        '军工': {
            'keywords': ['军工', '国防', '军队', '武器装备', '军民融合', '航天',
                        '航母', '战机', '导弹'],
            'stocks': ['600893.SH', '600760.SH', '000768.SZ'],
            'stock_names': ['航发动力', '中航沈飞', '中航西飞']
        },
        
        # 农业
        '农业': {
            'keywords': ['农业', '粮食', '种业', '猪肉', '养殖', '农产品',
                        '粮食安全', '乡村振兴'],
            'stocks': ['300189.SZ', '002714.SZ', '600598.SH'],
            'stock_names': ['神农种业', '牧原股份', '北大荒']
        },
    }
    
    # ========== 宏观政策关键词 ==========
    MACRO_KEYWORDS = {
        'critical': ['降准', '降息', '央行', '证监会', '美联储', '加息', '缩表',
                    '重大政策', '国务院', '政治局', '中央经济工作会议'],
        'high': ['财政部', '发改委', '产业政策', '刺激政策', '贸易战', '关税',
                '汇率', '人民币', '美元', '外资'],
        'medium': ['地方政策', '行业政策', '监管', '规范', '指导意见']
    }
    
    def __init__(self):
        self.db_path = str(DB_PATH)
    
    def _is_china_related(self, title: str, content: str = '') -> Tuple[bool, str]:
        """
        判断新闻是否与中国相关
        
        优先级：
        1. 先检查是否明确是其他国家的新闻（高优先级排除）
        2. 再检查是否有中国标识
        3. 金融类新闻需要额外确认
        
        Returns:
            (是否中国相关, 排除原因)
        """
        text = f"{title} {content}"
        
        # 1. 检查是否明确是其他国家的新闻（优先排除）
        for country, patterns in self.EXCLUDE_PATTERNS.items():
            for pattern in patterns:
                if pattern in text:
                    # 找到了外国标识，检查是否有明确的中国标识来覆盖
                    # 中国特有标识（必须明确提到中国）
                    china_only = ['中国', '中国人民银行', '我国', '国内', 'A股', '沪深']
                    has_explicit_china = any(cid in text for cid in china_only)
                    
                    if not has_explicit_china:
                        # 没有明确中国标识，认为是外国新闻
                        return False, f"{country}新闻"
        
        # 2. 检查是否有中国标识
        has_china = any(cid in text for cid in self.CHINA_IDENTIFIERS)
        
        # 3. 对于银行/金融类新闻，必须确认是中国相关
        financial_keywords = ['银行', '央行', '降准', '降息', 'LPR', '货币政策']
        is_financial = any(kw in text for kw in financial_keywords)
        
        if is_financial and not has_china:
            # 金融类新闻没有中国标识，可能是其他国家
            return False, "未明确中国金融政策"
        
        return True, ""
    
    def analyze_news(self, title: str, content: str = '') -> List[SectorImpact]:
        """
        分析新闻影响的板块
        
        Args:
            title: 新闻标题
            content: 新闻内容
        
        Returns:
            受影响的板块列表
        """
        text = f"{title} {content}".lower()
        
        # 国家/地区过滤
        is_china, exclude_reason = self._is_china_related(title, content)
        if not is_china:
            # 非中国相关新闻，只返回空列表（不关联A股板块）
            return []
        
        impacts = []
        
        for sector_name, config in self.SECTOR_KEYWORDS.items():
            matched_keywords = []
            
            for keyword in config['keywords']:
                if keyword.lower() in text:
                    matched_keywords.append(keyword)
            
            if matched_keywords:
                # 判断影响方向（利好/利空）
                impact_type = self._determine_impact_direction(text, sector_name)
                
                # 判断影响级别
                impact_level = self._determine_impact_level(text, matched_keywords)
                
                # 生成影响逻辑
                reasoning = self._generate_reasoning(sector_name, matched_keywords, impact_type)
                
                impacts.append(SectorImpact(
                    sector_name=sector_name,
                    impact_type=impact_type,
                    impact_level=impact_level,
                    reasoning=reasoning,
                    related_keywords=matched_keywords
                ))
        
        # 按影响级别排序
        level_order = {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}
        impacts.sort(key=lambda x: level_order.get(x.impact_level, 4))
        
        return impacts
    
    def _determine_impact_direction(self, text: str, sector: str) -> str:
        """判断影响方向：利好/利空/中性"""
        # 利空关键词
        negative_words = ['下跌', '大跌', '暴跌', '利空', '制裁', '限制', '禁止',
                         '减少', '下降', '萎缩', '衰退', '危机', '冲突', '战争',
                         '供应增加', '产能过剩', '价格战', '亏损', '暴雷']
        
        # 利好关键词
        positive_words = ['上涨', '大涨', '暴涨', '利好', '支持', '鼓励', '促进',
                         '增加', '增长', '扩张', '景气', '复苏', '突破', '创新',
                         '供不应求', '涨价', '盈利', '预增']
        
        negative_count = sum(1 for w in negative_words if w in text)
        positive_count = sum(1 for w in positive_words if w in text)
        
        # 特殊情况：美伊和谈对石油是利空
        if sector == '石油' and any(k in text for k in ['和谈', '解禁', '增产', '供应增加']):
            return 'negative'
        
        # 特殊情况：制裁对石油是利好
        if sector == '石油' and any(k in text for k in ['制裁', '禁运', '冲突升级']):
            return 'positive'
        
        if negative_count > positive_count:
            return 'negative'
        elif positive_count > negative_count:
            return 'positive'
        else:
            return 'neutral'
    
    def _determine_impact_level(self, text: str, matched_keywords: List[str]) -> str:
        """判断影响级别"""
        # 检查宏观关键词
        for level, keywords in self.MACRO_KEYWORDS.items():
            for kw in keywords:
                if kw in text:
                    return level
        
        # 根据匹配关键词数量
        if len(matched_keywords) >= 5:
            return 'high'
        elif len(matched_keywords) >= 3:
            return 'medium'
        else:
            return 'low'
    
    def _generate_reasoning(self, sector: str, keywords: List[str], impact_type: str) -> str:
        """生成影响逻辑说明"""
        type_map = {'positive': '利好', 'negative': '利空', 'neutral': '中性影响'}
        
        if sector == '石油' and '和谈' in str(keywords):
            return f"美伊和谈进展→伊朗石油可能解禁→全球供应增加→油价承压→石油股{type_map[impact_type]}"
        
        if sector == '石油' and '制裁' in str(keywords):
            return f"制裁升级→伊朗石油出口受限→供应紧张→油价上涨→石油股{type_map[impact_type]}"
        
        return f"涉及关键词: {', '.join(keywords[:3])} → 板块{type_map[impact_type]}"
    
    def get_sector_stocks(self, sector_name: str) -> List[Dict]:
        """获取板块相关股票"""
        if sector_name not in self.SECTOR_KEYWORDS:
            return []
        
        config = self.SECTOR_KEYWORDS[sector_name]
        stocks = []
        
        for code, name in zip(config['stocks'], config['stock_names']):
            stocks.append({
                'code': code,
                'name': name,
                'sector': sector_name
            })
        
        return stocks
    
    def generate_stock_opinions(self, sector_impacts: List[SectorImpact]) -> List[StockOpinion]:
        """
        根据板块影响生成个股操作建议
        
        Args:
            sector_impacts: 板块影响分析列表
        
        Returns:
            个股操作建议列表
        """
        opinions = []
        
        for impact in sector_impacts:
            stocks = self.get_sector_stocks(impact.sector_name)
            
            for stock in stocks:
                # 根据影响类型生成建议
                if impact.impact_type == 'negative':
                    action = 'avoid'
                    action_cn = '回避/减仓'
                    urgency = 'immediate' if impact.impact_level in ['critical', 'high'] else 'today'
                elif impact.impact_type == 'positive':
                    action = 'buy'
                    action_cn = '关注/建仓'
                    urgency = 'today' if impact.impact_level in ['critical', 'high'] else 'watch'
                else:
                    action = 'hold'
                    action_cn = '观望'
                    urgency = 'watch'
                
                opinions.append(StockOpinion(
                    code=stock['code'],
                    name=stock['name'],
                    action=action,
                    action_cn=action_cn,
                    reason=impact.reasoning,
                    urgency=urgency
                ))
        
        return opinions
    
    def format_analysis_report(self, title: str, sector_impacts: List[SectorImpact], 
                               opinions: List[StockOpinion]) -> str:
        """
        格式化分析报告（飞书友好格式）
        """
        if not sector_impacts:
            return ""
        
        # 影响级别图标
        level_emoji = {
            'critical': '[CRIT]',
            'high': '[HIGH]',
            'medium': '[MED]',
            'low': '[LOW]'
        }
        
        # 影响类型图标
        type_emoji = {
            'positive': '[UP]',
            'negative': '[DOWN]',
            'neutral': '[NEU]'
        }
        
        lines = [
            f"{level_emoji.get(sector_impacts[0].impact_level, '[LOW]')} 新闻板块分析",
            "=" * 30,
            f"[NEWS] {title[:50]}..." if len(title) > 50 else f"[NEWS] {title}",
            "",
            "[SECTORS] 影响板块："
        ]
        
        for impact in sector_impacts[:3]:  # 最多显示3个板块
            emoji = type_emoji.get(impact.impact_type, '➖')
            lines.append(f"  {emoji} {impact.sector_name} ({impact.impact_level})")
            lines.append(f"     └─ {impact.reasoning[:60]}...")
        
        if opinions:
            lines.extend([
                "",
                "[ACTION] 操作建议："
            ])
            
            # 按紧急程度排序
            urgency_order = {'immediate': 0, 'today': 1, 'watch': 2, 'none': 3}
            sorted_opinions = sorted(opinions, key=lambda x: urgency_order.get(x.urgency, 4))
            
            for op in sorted_opinions[:5]:  # 最多显示5个
                urgency_marker = {'immediate': '[NOW]', 'today': '[TODAY]', 'watch': '[WATCH]', 'none': '[HOLD]'}
                lines.append(f"  {urgency_marker.get(op.urgency, '[HOLD]')} {op.name}({op.code.split('.')[0]}): {op.action_cn}")
                lines.append(f"     -> {op.reason[:50]}...")
        
        lines.append("=" * 30)
        
        return "\n".join(lines)


class NewsTimelineAnalyzer:
    """
    新闻时间线分析器
    
    针对重大新闻，自动梳理48小时内相关事件时间线
    识别信息矛盾点，判断新闻可信度
    """
    
    # 地缘冲突相关关键词
    GEOPOLITICAL_KEYWORDS = {
        '伊朗': ['伊朗', '美伊', '伊朗核', '伊朗石油', '伊朗制裁'],
        '中东': ['中东', '以色列', '沙特', '也门', '胡塞', '哈马斯'],
        '俄乌': ['俄罗斯', '乌克兰', '俄乌', '普京', '泽连斯基'],
        '台海': ['台湾', '台海', '两岸', '军演'],
        '南海': ['南海', '菲律宾', '黄岩岛', '仁爱礁'],
    }
    
    def __init__(self):
        self.db_path = str(DB_PATH)
    
    def is_geopolitical_news(self, title: str, content: str = '') -> Tuple[bool, str]:
        """
        判断是否为地缘冲突类新闻
        
        Returns:
            (是否地缘冲突, 冲突类型)
        """
        text = f"{title} {content}".lower()
        
        for conflict_type, keywords in self.GEOPOLITICAL_KEYWORDS.items():
            for keyword in keywords:
                if keyword.lower() in text:
                    return True, conflict_type
        
        return False, ''
    
    def query_related_news(self, keywords: List[str], hours: int = 48) -> List[Dict]:
        """
        查询数据库中过去N小时相关新闻
        
        Args:
            keywords: 关键词列表
            hours: 时间范围（小时）
        
        Returns:
            相关新闻列表，按时间排序
        """
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 构建关键词匹配条件
            keyword_conditions = []
            for kw in keywords:
                keyword_conditions.append(f"title LIKE '%{kw}%'")
                keyword_conditions.append(f"content LIKE '%{kw}%'")
            
            keyword_sql = ' OR '.join(keyword_conditions)
            
            # 查询过去N小时的新闻
            query = f"""
                SELECT 
                    id, title, content, source, source_id,
                    impact_score, sentiment, publish_time
                FROM news_records 
                WHERE ({keyword_sql})
                    AND publish_time >= datetime('now', '-{hours} hours')
                ORDER BY publish_time ASC
            """
            
            cursor.execute(query)
            rows = cursor.fetchall()
            
            news_list = []
            for row in rows:
                news_list.append({
                    'id': row[0],
                    'title': row[1],
                    'content': row[2] or '',
                    'source': row[3],
                    'source_id': row[4],
                    'impact_score': row[5],
                    'sentiment': row[6],
                    'publish_time': row[7]
                })
            
            conn.close()
            return news_list
            
        except Exception as e:
            print(f"[ERROR] 查询相关新闻失败: {e}")
            return []
    
    def analyze_timeline(self, current_news: Dict) -> Dict:
        """
        分析新闻时间线
        
        Args:
            current_news: 当前新闻 {'title': str, 'content': str}
        
        Returns:
            {
                'is_geopolitical': bool,
                'conflict_type': str,
                'timeline': List[Dict],  # 时间线事件
                'contradictions': List[str],  # 矛盾点
                'credibility': str,  # 可信度
                'trend': str,  # 趋势判断
            }
        """
        title = current_news.get('title', '')
        content = current_news.get('content', '')
        
        # 判断是否为地缘冲突
        is_geo, conflict_type = self.is_geopolitical_news(title, content)
        
        if not is_geo:
            return {
                'is_geopolitical': False,
                'conflict_type': '',
                'timeline': [],
                'contradictions': [],
                'credibility': 'normal',
                'trend': ''
            }
        
        # 获取相关关键词
        keywords = self.GEOPOLITICAL_KEYWORDS.get(conflict_type, [])
        
        # 查询48小时内相关新闻
        related_news = self.query_related_news(keywords, hours=48)
        
        # 构建时间线
        timeline = []
        for news in related_news:
            timeline.append({
                'time': news['publish_time'],
                'title': news['title'],
                'source': news['source'],
                'impact_score': news['impact_score'],
                'sentiment': news['sentiment']
            })
        
        # 识别矛盾点
        contradictions = self._identify_contradictions(timeline)
        
        # 判断可信度
        credibility = self._assess_credibility(timeline, contradictions)
        
        # 趋势判断
        trend = self._analyze_trend(timeline, conflict_type)
        
        return {
            'is_geopolitical': True,
            'conflict_type': conflict_type,
            'timeline': timeline,
            'contradictions': contradictions,
            'credibility': credibility,
            'trend': trend
        }
    
    def _identify_contradictions(self, timeline: List[Dict]) -> List[str]:
        """识别时间线中的矛盾点"""
        contradictions = []
        
        if len(timeline) < 2:
            return contradictions
        
        # 检查立场反转
        sentiments = [n.get('sentiment', 'neutral') for n in timeline]
        
        # 积极→消极 或 消极→积极 的反转
        for i in range(1, len(sentiments)):
            prev_time = str(timeline[i-1]['time'])[:16] if timeline[i-1]['time'] else '未知时间'
            curr_time = str(timeline[i]['time'])[:16] if timeline[i]['time'] else '未知时间'
            if sentiments[i-1] == 'positive' and sentiments[i] == 'negative':
                contradictions.append(f"立场反转：{prev_time}乐观 → {curr_time}悲观")
            elif sentiments[i-1] == 'negative' and sentiments[i] == 'positive':
                contradictions.append(f"立场反转：{prev_time}悲观 → {curr_time}乐观")
        
        # 检查信息冲突（简单关键词匹配）
        keywords_positive = ['和谈', '谈判', '缓和', '进展', '积极']
        keywords_negative = ['冲突', '制裁', '升级', '打击', '拒绝']
        
        has_positive = any(kw in str(timeline).lower() for kw in keywords_positive)
        has_negative = any(kw in str(timeline).lower() for kw in keywords_negative)
        
        if has_positive and has_negative:
            contradictions.append("信息冲突：同时存在'和谈'与'冲突升级'信号")
        
        return contradictions
    
    def _assess_credibility(self, timeline: List[Dict], contradictions: List[str]) -> str:
        """评估新闻可信度"""
        if len(timeline) == 0:
            return 'unknown'
        
        # 有矛盾点 → 需谨慎
        if len(contradictions) >= 2:
            return 'low'
        elif len(contradictions) == 1:
            return 'medium'
        
        # 多源印证 → 可信度高
        sources = set(n.get('source', '') for n in timeline)
        if len(sources) >= 3:
            return 'high'
        
        return 'medium'
    
    def _analyze_trend(self, timeline: List[Dict], conflict_type: str) -> str:
        """分析事件趋势"""
        if len(timeline) < 2:
            return 'insufficient_data'
        
        # 取最近3条判断趋势
        recent = timeline[-3:]
        recent_sentiments = [n.get('sentiment', 'neutral') for n in recent]
        
        positive_count = recent_sentiments.count('positive')
        negative_count = recent_sentiments.count('negative')
        
        if conflict_type == '伊朗':
            if positive_count > negative_count:
                return '和谈进展，油价承压'
            elif negative_count > positive_count:
                return '冲突升级，油价上涨'
            else:
                return '局势胶着，油价震荡'
        
        if conflict_type == '俄乌':
            if positive_count > negative_count:
                return '局势缓和，风险偏好回升'
            elif negative_count > positive_count:
                return '冲突持续，避险资产受益'
            else:
                return '局势不明，市场观望'
        
        return '趋势待观察'
    
    def format_timeline_report(self, analysis: Dict, current_title: str) -> str:
        """格式化时间线报告"""
        if not analysis['is_geopolitical']:
            return ""
        
        lines = [
            "🔴 重大地缘事件深度分析",
            "=" * 35,
            f"【当前】{current_title[:50]}..." if len(current_title) > 50 else f"【当前】{current_title}",
            "",
            f"【48小时时间线】共{len(analysis['timeline'])}条相关新闻"
        ]
        
        # 显示时间线（最多5条）
        for i, event in enumerate(analysis['timeline'][-5:], 1):
            time_str = event['time'][:16] if event['time'] else '未知时间'
            emoji = {'positive': '🟢', 'negative': '🔴', 'neutral': '⚪'}.get(event['sentiment'], '⚪')
            lines.append(f"{i}. {time_str} {emoji} {event['title'][:40]}...")
        
        # 矛盾点
        if analysis['contradictions']:
            lines.extend([
                "",
                "【⚠️ 矛盾点识别】"
            ])
            for contra in analysis['contradictions']:
                lines.append(f"  • {contra}")
        
        # 可信度
        cred_emoji = {'high': '✅', 'medium': '⚠️', 'low': '❌', 'unknown': '❓'}
        lines.extend([
            "",
            f"【可信度】{cred_emoji.get(analysis['credibility'], '❓')} {analysis['credibility']}"
        ])
        
        # 趋势判断
        lines.extend([
            "",
            f"【趋势判断】{analysis['trend']}"
        ])
        
        lines.append("=" * 35)
        
        return "\n".join(lines)


class NewsAnalyzerPipeline:
    """
    新闻分析流水线
    
    整合采集→分析→推送的完整流程
    """
    
    def __init__(self):
        self.sector_analyzer = NewsSectorAnalyzer()
        self.timeline_analyzer = NewsTimelineAnalyzer()
    
    def analyze_and_format(self, news_item: Dict) -> Optional[str]:
        """
        分析单条新闻并格式化输出（标准版）
        
        Args:
            news_item: {'title': str, 'content': str, 'source': str, ...}
        
        Returns:
            格式化后的分析文本，如果没有影响板块则返回None
        """
        title = news_item.get('title', '')
        content = news_item.get('content', '')
        
        # 分析板块影响
        sector_impacts = self.sector_analyzer.analyze_news(title, content)
        
        if sector_impacts:
            # 生成个股建议
            opinions = self.sector_analyzer.generate_stock_opinions(sector_impacts)
            # 格式化报告
            return self.sector_analyzer.format_analysis_report(title, sector_impacts, opinions)
        
        return None
    
    def analyze_and_format_timeline(self, news_item: Dict) -> Optional[str]:
        """
        分析单条新闻并格式化输出（48小时时间线深度版）
        
        专用于地缘冲突等重大新闻，追溯48小时上下文
        
        Args:
            news_item: {'title': str, 'content': str, 'id': int, ...}
        
        Returns:
            格式化后的时间线分析报告，如果不是地缘冲突则返回None
        """
        title = news_item.get('title', '')
        content = news_item.get('content', '')
        
        # 先做时间线分析
        timeline_analysis = self.timeline_analyzer.analyze_timeline({
            'title': title,
            'content': content
        })
        
        if not timeline_analysis['is_geopolitical']:
            return None
        
        reports = []
        
        # 1. 时间线报告
        timeline_report = self.timeline_analyzer.format_timeline_report(timeline_analysis, title)
        if timeline_report:
            reports.append(timeline_report)
        
        # 2. 板块影响报告
        sector_impacts = self.sector_analyzer.analyze_news(title, content)
        if sector_impacts:
            opinions = self.sector_analyzer.generate_stock_opinions(sector_impacts)
            sector_report = self.sector_analyzer.format_analysis_report(title, sector_impacts, opinions)
            if sector_report:
                reports.append(sector_report)
        
        # 合并报告
        if reports:
            return "\n\n".join(reports)
        
        return None
    
    def batch_analyze(self, news_list: List[Dict]) -> List[Tuple[Dict, str]]:
        """
        批量分析新闻
        
        Returns:
            [(news_item, analysis_report), ...]
        """
        results = []
        
        for news in news_list:
            report = self.analyze_and_format(news)
            if report:
                results.append((news, report))
        
        return results


# ========== 便捷函数 ==========

def analyze_news(title: str, content: str = '') -> Dict:
    """
    便捷函数：分析单条新闻
    
    Returns:
        {
            'sectors': [SectorImpact, ...],
            'opinions': [StockOpinion, ...],
            'has_impact': bool
        }
    """
    analyzer = NewsSectorAnalyzer()
    sectors = analyzer.analyze_news(title, content)
    opinions = analyzer.generate_stock_opinions(sectors)
    
    return {
        'sectors': sectors,
        'opinions': opinions,
        'has_impact': len(sectors) > 0
    }


def format_news_alert(title: str, content: str = '') -> Optional[str]:
    """
    便捷函数：格式化新闻预警
    
    如果新闻不影响任何板块，返回None
    """
    pipeline = NewsAnalyzerPipeline()
    return pipeline.analyze_and_format({
        'title': title,
        'content': content
    })


# ========== 测试 ==========
if __name__ == '__main__':
    # 测试美伊和谈新闻
    test_cases = [
        {
            'title': '伊朗外长：希望与美国再次谈判 战争石油出口',
            'content': '伊朗能源部长表示，希望与美国再次谈判战争石油出口问题。'
        },
        {
            'title': '特朗普：将停止对伊朗和以色列的关税',
            'content': '特朗普表示将停止对伊朗和以色列的关税，这可能会缓解中东紧张局势。'
        },
        {
            'title': '央行宣布降准0.5个百分点',
            'content': '中国人民银行宣布下调存款准备金率0.5个百分点，释放流动性约1万亿元。'
        },
        {
            'title': '某公司业绩预增50%',
            'content': '某公司发布业绩预告，预计净利润同比增长50%。'
        }
    ]
    
    print("=" * 60)
    print("新闻-板块关联分析测试")
    print("=" * 60)
    
    for i, news in enumerate(test_cases, 1):
        print(f"\n【测试案例 {i}】")
        print(f"标题: {news['title']}")
        
        result = analyze_news(news['title'], news['content'])
        
        if result['has_impact']:
            print(f"✅ 检测到 {len(result['sectors'])} 个受影响板块")
            for s in result['sectors']:
                print(f"   - {s.sector_name}: {s.impact_type} ({s.impact_level})")
            
            alert = format_news_alert(news['title'], news['content'])
            print(f"\n📱 推送内容预览:")
            print(alert)
        else:
            print("❌ 未检测到相关板块影响")
        
        print("-" * 60)
