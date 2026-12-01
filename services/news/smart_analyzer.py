#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
智能新闻分析路由器

根据新闻类型自动选择最佳分析策略：
- 地缘冲突 → 48小时时间线分析
- 政策发布 → 政策影响评估
- 业绩公告 → 业绩超预期分析
- 行业动态 → 板块联动分析
- 公司公告 → 个股影响评估
"""

import re
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass
from enum import Enum


class NewsType(Enum):
    """新闻类型枚举"""
    GEOPOLITICAL = "geopolitical"      # 地缘冲突
    POLICY = "policy"                   # 政策发布
    EARNINGS = "earnings"               # 业绩公告
    INDUSTRY = "industry"               # 行业动态
    COMPANY = "company"                 # 公司公告
    MACRO = "macro"                     # 宏观数据
    MARKET = "market"                   # 市场动态
    UNKNOWN = "unknown"                 # 未知类型


@dataclass
class NewsClassification:
    """新闻分类结果"""
    news_type: NewsType
    subtype: str                        # 子类型
    confidence: float                   # 置信度 0-1
    keywords: List[str]                 # 匹配到的关键词
    priority: int                       # 处理优先级 1-10


class NewsTypeClassifier:
    """新闻类型分类器"""
    
    # 地缘冲突关键词
    GEOPOLITICAL_PATTERNS = {
        '伊朗': ['伊朗', '美伊', '伊朗核', '伊朗石油', '伊朗制裁', '霍尔木兹'],
        '中东': ['中东', '以色列', '沙特', '也门', '胡塞', '哈马斯', '加沙', '黎巴嫩'],
        '俄乌': ['俄罗斯', '乌克兰', '俄乌', '普京', '泽连斯基', '北约东扩'],
        '台海': ['台湾', '台海', '两岸', '军演', '台军'],
        '南海': ['南海', '菲律宾', '黄岩岛', '仁爱礁', '岛礁'],
        '朝鲜': ['朝鲜', '金正恩', '朝核', '半岛局势'],
        '中美': ['中美', '贸易战', '关税', '科技封锁', '脱钩'],
    }
    
    # 政策发布关键词
    POLICY_PATTERNS = {
        '货币政策': ['降准', '降息', 'LPR', 'MLF', '逆回购', '央行', '货币政策'],
        '财政政策': ['专项债', '基建', '财政刺激', '减税降费', '国债'],
        '产业政策': ['补贴', '扶持政策', '十四五', '新基建', '双碳'],
        '监管政策': ['监管', '整顿', '反垄断', '合规', '备案'],
        '房地产政策': ['限购', '限贷', '房贷利率', '保交楼', '因城施策'],
    }
    
    # 业绩公告关键词
    EARNINGS_PATTERNS = {
        '业绩预告': ['业绩预告', '预增', '预减', '扭亏', '亏损'],
        '财报发布': ['年报', '季报', '半年报', '营收', '净利润', 'EPS'],
        '分红送转': ['分红', '送转', '派息', '高送转', '股息'],
        '业绩说明会': ['业绩说明会', '投资者交流', '路演'],
    }
    
    # 行业动态关键词
    INDUSTRY_PATTERNS = {
        '价格变动': ['涨价', '跌价', '价格', '供需', '库存'],
        '技术突破': ['技术突破', '量产', '良品率', '专利', '研发'],
        '订单合同': ['订单', '合同', '中标', '采购', '框架协议'],
        '产能扩张': ['扩产', '投产', '产能', '产线', '基地建设'],
        '并购重组': ['并购', '重组', '收购', '合并', '资产注入'],
    }
    
    # 公司公告关键词
    COMPANY_PATTERNS = {
        '股权变动': ['增持', '减持', '回购', '股权激励', '员工持股'],
        '重大事项': ['停牌', '复牌', '退市', 'ST', '风险提示'],
        '融资活动': ['定增', '配股', '发债', '可转债', '募资'],
        '人事变动': ['董事长', '总经理', '高管', '辞职', '任命'],
    }
    
    # 宏观数据关键词
    MACRO_PATTERNS = {
        '经济数据': ['GDP', 'CPI', 'PPI', 'PMI', '工业增加值', '社零'],
        '金融数据': ['M2', '社融', '信贷', '存款', '贷款'],
        '外贸数据': ['进出口', '贸易顺差', '外汇储备', '汇率'],
        '就业数据': ['失业率', '就业', '非农数据', '劳动力'],
    }
    
    # 市场动态关键词
    MARKET_PATTERNS = {
        '资金流向': ['北向资金', '主力资金', '外资', '机构', '基金'],
        '市场情绪': ['涨停', '跌停', '成交量', '成交额', '换手率'],
        '指数表现': ['上证指数', '创业板', '沪深300', '科创板'],
        '外围市场': ['美股', '港股', '日经', '欧股', '富时'],
    }
    
    def classify(self, title: str, content: str = '') -> NewsClassification:
        """
        对新闻进行分类
        
        Returns:
            NewsClassification: 分类结果
        """
        text = f"{title} {content}"
        
        # 按优先级检查各类别
        checks = [
            (NewsType.GEOPOLITICAL, self.GEOPOLITICAL_PATTERNS, 10),
            (NewsType.POLICY, self.POLICY_PATTERNS, 9),
            (NewsType.EARNINGS, self.EARNINGS_PATTERNS, 8),
            (NewsType.MACRO, self.MACRO_PATTERNS, 7),
            (NewsType.INDUSTRY, self.INDUSTRY_PATTERNS, 6),
            (NewsType.COMPANY, self.COMPANY_PATTERNS, 5),
            (NewsType.MARKET, self.MARKET_PATTERNS, 4),
        ]
        
        for news_type, patterns, priority in checks:
            matched_keywords = []
            matched_subtype = None
            match_count = 0
            
            for subtype, keywords in patterns.items():
                for kw in keywords:
                    if kw in text:
                        matched_keywords.append(kw)
                        match_count += 1
                        if not matched_subtype:
                            matched_subtype = subtype
            
            if match_count > 0:
                confidence = min(match_count / 3, 1.0)  # 最多3个关键词达到100%置信度
                return NewsClassification(
                    news_type=news_type,
                    subtype=matched_subtype or 'general',
                    confidence=confidence,
                    keywords=list(set(matched_keywords)),
                    priority=priority
                )
        
        # 默认返回未知类型
        return NewsClassification(
            news_type=NewsType.UNKNOWN,
            subtype='general',
            confidence=0.0,
            keywords=[],
            priority=1
        )


class SmartNewsAnalyzer:
    """智能新闻分析器"""
    
    # 假消息/谣言关键词
    FAKE_NEWS_KEYWORDS = [
        '网传', '传闻', '据说', '有消息称', '知情人士透露',
        '小道消息', '内部消息', '未经证实', '暂未确认',
        '或', '可能', '或将', '有望', '预期', '预计'
    ]
    
    # 可信来源白名单
    TRUSTED_SOURCES = [
        '新华社', '央视新闻', '人民日报', '证券时报', '上海证券报',
        '中国证券报', '财联社', '华尔街见闻', '新浪财经', '东方财富',
        '央行', '证监会', '银保监会', '发改委', '财政部'
    ]
    
    def __init__(self):
        self.classifier = NewsTypeClassifier()
    
    def _assess_credibility(self, news_item: Dict) -> Tuple[float, List[str]]:
        """
        评估新闻可信度
        
        Returns:
            (可信度分数0-1, 警告信息列表)
        """
        title = news_item.get('title', '')
        content = news_item.get('content', '')
        source = news_item.get('source', '')
        warnings = []
        score = 1.0
        
        # 1. 检查来源可信度
        if source:
            is_trusted = any(ts in source for ts in self.TRUSTED_SOURCES)
            if not is_trusted:
                score -= 0.1
                warnings.append(f"来源'{source}'非权威媒体")
        else:
            score -= 0.2
            warnings.append("来源未知")
        
        # 2. 检查不确定性词汇
        text = f"{title} {content}"
        uncertain_count = sum(1 for kw in self.FAKE_NEWS_KEYWORDS if kw in text)
        if uncertain_count >= 3:
            score -= 0.3
            warnings.append(f"含{uncertain_count}处不确定性表述")
        elif uncertain_count >= 1:
            score -= 0.1
            warnings.append("含不确定性表述")
        
        # 3. 检查是否有具体数据支撑
        has_numbers = bool(re.search(r'\d+\.?\d*%?', text))
        if not has_numbers:
            score -= 0.1
            warnings.append("无具体数据支撑")
        
        # 4. 检查标题党特征
        sensational_words = ['震惊', '重磅', '突发', '大消息', '重大', '超级']
        sensational_count = sum(1 for w in sensational_words if w in title)
        if sensational_count >= 2:
            score -= 0.2
            warnings.append("标题党嫌疑")
        
        return max(score, 0), warnings
    
    def analyze(self, news_item: Dict) -> Dict:
        """
        智能分析单条新闻
        
        Args:
            news_item: {'title': str, 'content': str, 'impact_score': int, ...}
        
        Returns:
            {
                'classification': NewsClassification,
                'strategy': str,           # 分析策略名称
                'analysis_result': str,    # 分析结果文本
                'action_required': bool,   # 是否需要推送
                'priority': int,           # 推送优先级 1-10
                'credibility': float,      # 可信度 0-1
                'credibility_warnings': List[str]  # 可信度警告
            }
        """
        title = news_item.get('title', '')
        content = news_item.get('content', '')
        impact_score = news_item.get('impact_score', 0)
        
        # 0. 评估可信度（先评估，避免分析假消息）
        credibility, warnings = self._assess_credibility(news_item)
        
        # 可信度低于0.5的新闻，降低推送优先级或跳过
        if credibility < 0.3:
            return {
                'classification': NewsClassification(
                    news_type=NewsType.UNKNOWN,
                    subtype='suspected_fake',
                    confidence=0,
                    keywords=[],
                    priority=0
                ),
                'strategy': 'skip',
                'analysis_result': f"⚠️ 可信度过低({credibility:.0%})，疑似假消息\n警告: {'; '.join(warnings)}",
                'action_required': False,
                'priority': 0,
                'credibility': credibility,
                'credibility_warnings': warnings
            }
        
        # 1. 分类新闻
        classification = self.classifier.classify(title, content)
        
        # 2. 根据类型选择分析策略
        if classification.news_type == NewsType.GEOPOLITICAL:
            result = self._analyze_geopolitical(news_item, classification)
        elif classification.news_type == NewsType.POLICY:
            result = self._analyze_policy(news_item, classification)
        elif classification.news_type == NewsType.EARNINGS:
            result = self._analyze_earnings(news_item, classification)
        elif classification.news_type == NewsType.INDUSTRY:
            result = self._analyze_industry(news_item, classification)
        elif classification.news_type == NewsType.MACRO:
            result = self._analyze_macro(news_item, classification)
        elif classification.news_type == NewsType.COMPANY:
            result = self._analyze_company(news_item, classification)
        elif classification.news_type == NewsType.MARKET:
            result = self._analyze_market(news_item, classification)
        else:
            result = self._analyze_generic(news_item, classification)
        
        # 3. 判断是否需要推送（传入可信度）
        action_required = self._should_push(classification, impact_score, result, credibility)
        
        # 4. 根据可信度调整优先级（推送决策已在_should_push中完成）
        if credibility < 0.8:
            # 可信度70-80%，降低优先级
            classification.priority = max(classification.priority - 2, 1)
            warnings.append("⚠️ 可信度一般，降低推送优先级")
        
        return {
            'classification': classification,
            'strategy': result.get('strategy', 'generic'),
            'analysis_result': result.get('report', ''),
            'action_required': action_required,
            'priority': classification.priority,
            'credibility': credibility,
            'credibility_warnings': warnings
        }
    
    def _analyze_geopolitical(self, news_item: Dict, classification: NewsClassification) -> Dict:
        """地缘冲突分析 - 48小时时间线"""
        from services.news.news_analyzer import NewsTimelineAnalyzer
        
        analyzer = NewsTimelineAnalyzer()
        timeline_analysis = analyzer.analyze_timeline(news_item)
        
        if timeline_analysis['is_geopolitical']:
            report = analyzer.format_timeline_report(timeline_analysis, news_item.get('title', ''))
            return {
                'strategy': '48h_timeline',
                'report': report,
                'data': timeline_analysis
            }
        
        return {'strategy': '48h_timeline', 'report': '', 'data': {}}
    
    def _analyze_policy(self, news_item: Dict, classification: NewsClassification) -> Dict:
        """政策分析 - 影响评估+受益板块"""
        from services.news.news_analyzer import NewsSectorAnalyzer
        
        analyzer = NewsSectorAnalyzer()
        title = news_item.get('title', '')
        content = news_item.get('content', '')
        
        # 分析受益板块
        sector_impacts = analyzer.analyze_news(title, content)
        
        # 生成政策影响报告
        lines = [
            "📋 政策影响分析",
            "=" * 35,
            f"【政策类型】{classification.subtype}",
            f"【关键词】{', '.join(classification.keywords[:5])}",
            ""
        ]
        
        if sector_impacts:
            lines.append("【受益板块】")
            for impact in sector_impacts:
                direction = "利好" if impact.impact_type == 'positive' else "利空" if impact.impact_type == 'negative' else "中性"
                lines.append(f"  • {impact.sector_name}: {direction} ({impact.impact_level})")
            
            # 生成个股建议
            opinions = analyzer.generate_stock_opinions(sector_impacts)
            if opinions:
                lines.extend(["", "【相关个股】"])
                for op in opinions[:5]:
                    lines.append(f"  {op.action_cn} {op.name}({op.code})")
        else:
            lines.append("【影响评估】需进一步观察政策细则")
        
        lines.append("=" * 35)
        
        return {
            'strategy': 'policy_impact',
            'report': '\n'.join(lines),
            'data': {'sectors': sector_impacts}
        }
    
    def _analyze_earnings(self, news_item: Dict, classification: NewsClassification) -> Dict:
        """业绩分析 - 超预期判断"""
        title = news_item.get('title', '')
        content = news_item.get('content', '')
        
        # 判断业绩类型
        is_positive = any(kw in title for kw in ['预增', '扭亏', '大增', '超预期'])
        is_negative = any(kw in title for kw in ['预减', '亏损', '下滑', '不及预期'])
        
        # 提取业绩数字
        numbers = re.findall(r'(\d+(?:\.\d+)?)%', title + content)
        change_pct = float(numbers[0]) if numbers else None
        
        lines = [
            "📊 业绩公告分析",
            "=" * 35,
            f"【公告类型】{classification.subtype}",
        ]
        
        if change_pct:
            direction = "📈" if change_pct > 0 else "📉"
            lines.append(f"【业绩变动】{direction} {change_pct:+.1f}%")
        
        if is_positive:
            lines.extend([
                "【判断】业绩向好",
                "【影响】短期利好，关注持续性"
            ])
        elif is_negative:
            lines.extend([
                "【判断】业绩承压", 
                "【影响】短期利空，观察市场反应"
            ])
        else:
            lines.append("【判断】业绩平稳")
        
        lines.append("=" * 35)
        
        return {
            'strategy': 'earnings_surprise',
            'report': '\n'.join(lines),
            'data': {'is_positive': is_positive, 'is_negative': is_negative, 'change_pct': change_pct}
        }
    
    def _analyze_industry(self, news_item: Dict, classification: NewsClassification) -> Dict:
        """行业动态分析 - 板块联动"""
        from services.news.news_analyzer import NewsSectorAnalyzer
        
        analyzer = NewsSectorAnalyzer()
        title = news_item.get('title', '')
        content = news_item.get('content', '')
        
        sector_impacts = analyzer.analyze_news(title, content)
        
        lines = [
            "🏭 行业动态分析",
            "=" * 35,
            f"【动态类型】{classification.subtype}",
            f"【关键词】{', '.join(classification.keywords[:5])}",
            ""
        ]
        
        if sector_impacts:
            lines.append("【影响板块】")
            for impact in sector_impacts:
                direction_emoji = {'positive': '📈', 'negative': '📉', 'neutral': '➡️'}.get(impact.impact_type, '➡️')
                lines.append(f"  {direction_emoji} {impact.sector_name}: {impact.reasoning}")
        
        lines.append("=" * 35)
        
        return {
            'strategy': 'industry_chain',
            'report': '\n'.join(lines),
            'data': {'sectors': sector_impacts}
        }
    
    def _analyze_macro(self, news_item: Dict, classification: NewsClassification) -> Dict:
        """宏观数据分析 - 市场影响"""
        lines = [
            "🌍 宏观数据分析",
            "=" * 35,
            f"【数据类型】{classification.subtype}",
            f"【关键词】{', '.join(classification.keywords[:5])}",
            "",
            "【市场影响】",
        ]
        
        # 根据数据类型判断影响
        if 'CPI' in classification.keywords:
            lines.append("  • CPI数据影响通胀预期和货币政策")
        if 'GDP' in classification.keywords:
            lines.append("  • GDP反映经济整体景气度")
        if 'PMI' in classification.keywords:
            lines.append("  • PMI是经济先行指标")
        
        lines.append("=" * 35)
        
        return {
            'strategy': 'macro_impact',
            'report': '\n'.join(lines),
            'data': {}
        }
    
    def _analyze_company(self, news_item: Dict, classification: NewsClassification) -> Dict:
        """公司公告分析 - 个股影响"""
        lines = [
            "🏢 公司公告分析",
            "=" * 35,
            f"【公告类型】{classification.subtype}",
            f"【关键词】{', '.join(classification.keywords[:5])}",
            ""
        ]
        
        # 根据公告类型判断影响
        if classification.subtype == '股权变动':
            if '增持' in title:
                lines.append("【影响】📈 增持显示股东信心，短期利好")
            elif '减持' in title:
                lines.append("【影响】📉 减持可能带来抛压，短期利空")
            elif '回购' in title:
                lines.append("【影响】📈 回购支撑股价，信号积极")
        elif classification.subtype == '重大事项':
            lines.append("【影响】重大事件，需密切关注进展")
        
        lines.append("=" * 35)
        
        return {
            'strategy': 'company_event',
            'report': '\n'.join(lines),
            'data': {}
        }
    
    def _analyze_market(self, news_item: Dict, classification: NewsClassification) -> Dict:
        """市场动态分析"""
        lines = [
            "📈 市场动态分析",
            "=" * 35,
            f"【动态类型】{classification.subtype}",
            ""
        ]
        
        if classification.subtype == '资金流向':
            lines.append("【关注点】资金流向反映机构态度")
        elif classification.subtype == '市场情绪':
            lines.append("【关注点】情绪指标判断市场热度")
        
        lines.append("=" * 35)
        
        return {
            'strategy': 'market_sentiment',
            'report': '\n'.join(lines),
            'data': {}
        }
    
    def _analyze_generic(self, news_item: Dict, classification: NewsClassification) -> Dict:
        """通用分析"""
        from services.news.news_analyzer import NewsSectorAnalyzer
        
        analyzer = NewsSectorAnalyzer()
        title = news_item.get('title', '')
        content = news_item.get('content', '')
        
        sector_impacts = analyzer.analyze_news(title, content)
        
        if sector_impacts:
            opinions = analyzer.generate_stock_opinions(sector_impacts)
            report = analyzer.format_analysis_report(title, sector_impacts, opinions)
            return {'strategy': 'generic_sector', 'report': report or '', 'data': {}}
        
        return {'strategy': 'generic', 'report': '', 'data': {}}
    
    def _should_push(self, classification: NewsClassification, impact_score: int, result: Dict, credibility: float = 1.0) -> bool:
        """
        判断是否需要推送 - 可信度优先
        
        推送规则：
        - 可信度 < 0.7：不推（无论什么类型）
        - 地缘冲突：必推（可信度≥0.7）
        - 政策发布：影响分≥50或关键词匹配
        - 业绩公告：影响分≥50或业绩变动超30%
        - 行业动态：影响分≥55
        - 公司公告：影响分≥55
        - 宏观数据：影响分≥55
        - 市场动态：影响分≥60
        - 未知类型：影响分≥65
        """
        # 可信度检查优先 - 低于70%不推
        if credibility < 0.7:
            return False
        
        # 地缘冲突：必推（但已通过可信度检查）
        if classification.news_type == NewsType.GEOPOLITICAL:
            return True
        
        # 政策发布：宽松阈值
        if classification.news_type == NewsType.POLICY:
            return impact_score >= 50 or classification.confidence >= 0.5
        
        # 业绩公告：宽松阈值
        if classification.news_type == NewsType.EARNINGS:
            data = result.get('data', {})
            change_pct = data.get('change_pct')
            if change_pct and abs(change_pct) >= 30:  # 业绩变动超30%就推
                return True
            return impact_score >= 50
        
        # 行业动态：中等阈值
        if classification.news_type == NewsType.INDUSTRY:
            return impact_score >= 55
        
        # 公司公告：中等阈值
        if classification.news_type == NewsType.COMPANY:
            return impact_score >= 55
        
        # 宏观数据：中等阈值
        if classification.news_type == NewsType.MACRO:
            return impact_score >= 55
        
        # 市场动态：较高阈值
        if classification.news_type == NewsType.MARKET:
            return impact_score >= 60
        
        # 未知类型：高阈值
        return impact_score >= 65


# ═══════════════════════════════════════════════════════════
# 便捷函数
# ═══════════════════════════════════════════════════════════

def smart_analyze_news(news_item: Dict) -> Dict:
    """
    智能分析新闻的便捷函数
    
    Args:
        news_item: {'title': str, 'content': str, 'impact_score': int, ...}
    
    Returns:
        分析结果字典
    """
    analyzer = SmartNewsAnalyzer()
    return analyzer.analyze(news_item)


def batch_smart_analyze(news_list: List[Dict]) -> List[Dict]:
    """
    批量智能分析
    
    Returns:
        需要推送的分析结果列表
    """
    analyzer = SmartNewsAnalyzer()
    results = []
    
    for news in news_list:
        result = analyzer.analyze(news)
        if result['action_required']:
            results.append(result)
    
    # 按优先级排序
    results.sort(key=lambda x: x['priority'], reverse=True)
    
    return results


if __name__ == '__main__':
    # 测试
    test_news = [
        {
            'title': '伊朗能源部长称准备再次谈判，释放石油出口信号',
            'content': '伊朗表示愿意就核问题与美国进行新一轮谈判',
            'impact_score': 75
        },
        {
            'title': '央行宣布降准0.5个百分点，释放流动性约1万亿元',
            'content': '为支持实体经济发展，促进综合融资成本稳中有降',
            'impact_score': 80
        },
        {
            'title': 'XX科技发布业绩预告，上半年净利润预增200%',
            'content': '受益于AI芯片需求爆发',
            'impact_score': 65
        }
    ]
    
    print("=" * 50)
    print("智能新闻分析测试")
    print("=" * 50)
    
    for news in test_news:
        result = smart_analyze_news(news)
        print(f"\n新闻: {news['title'][:40]}...")
        print(f"类型: {result['classification'].news_type.value}")
        print(f"策略: {result['strategy']}")
        print(f"推送: {'是' if result['action_required'] else '否'}")
        print(f"优先级: {result['priority']}")
        if result['analysis_result']:
            print(f"报告预览:\n{result['analysis_result'][:200]}...")
