#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
智能推理引擎 - 板块联动 + 情绪极值 + 消息验证
L3级智能推理，实现真正的AI驱动交易决策
"""

import sys
sys.path.insert(0, '.')

import logging
from datetime import datetime, timedelta
from typing import List, Dict, Tuple, Optional
from dataclasses import dataclass, field
from collections import defaultdict

from core.database import get_conn
from config.stock_strategy_table import get_stock_config

logger = logging.getLogger(__name__)


@dataclass
class SectorMove:
    """板块异动"""
    sector: str
    move_pct: float
    leading_stocks: List[str]  # 领涨股
    lagging_stocks: List[str]  # 滞涨股（机会）
    news_count: int
    avg_sentiment: float
    opportunity_score: int  # 机会评分 0-100


@dataclass
class EmotionExtreme:
    """情绪极值信号"""
    sector: str
    emotion_type: str  # 'overheated'(过热) / 'oversold'(过冷)
    emotion_score: float  # 情绪分数 -1~1
    news_count: int
    warning: str
    opportunity: str


@dataclass
class VerifiedNews:
    """验证后的新闻"""
    title: str
    source: str
    credibility: int  # 可信度 0-100
    verification_status: str  # 'confirmed'(已确认) / 'unverified'(未验证) / 'disputed'(存疑)
    cross_sources: List[str]  # 交叉验证来源
    impact_assessment: str


class IntelligenceEngine:
    """智能推理引擎"""
    
    def __init__(self):
        self.conn = get_conn()
    
    def close(self):
        if self.conn:
            self.conn.close()
    
    # ═══════════════════════════════════════════════════════════
    # A. 板块联动检测
    # ═══════════════════════════════════════════════════════════
    
    def detect_sector_rotation(self) -> List[SectorMove]:
        """
        检测板块轮动机会
        
        逻辑:
        1. 找出当前最热的板块（多股大涨）
        2. 识别领涨股（已经启动）
        3. 发现滞涨股（潜在机会）
        """
        sector_moves = []
        
        try:
            # 获取所有监控股的实时数据
            from core.tushare_client import get_client
            ts = get_client()
            
            # 获取监控列表
            cursor = self.conn.execute("SELECT ts_code FROM watchlist")
            watchlist = [row[0] for row in cursor.fetchall()]
            
            # 按板块分组
            sector_stocks = defaultdict(list)
            sector_changes = defaultdict(list)
            
            for ts_code in watchlist:
                try:
                    config = get_stock_config(ts_code)
                    df = ts.rt_k(ts_code=ts_code)
                    
                    if df is not None and not df.empty:
                        row = df.iloc[0]
                        price = float(row.get('close', 0))
                        pre_close = float(row.get('pre_close', price))
                        
                        if price > 0 and pre_close > 0:
                            change_pct = (price - pre_close) / pre_close * 100
                            sector_stocks[config.sector].append(ts_code)
                            sector_changes[config.sector].append({
                                'code': ts_code,
                                'name': config.name,
                                'change': change_pct
                            })
                except:
                    continue
            
            # 分析每个板块
            for sector, stocks in sector_stocks.items():
                if len(stocks) < 2:  # 板块内股票太少
                    continue
                
                changes = sector_changes[sector]
                avg_change = sum(c['change'] for c in changes) / len(changes)
                
                # 判断是否为热点板块
                if avg_change < 2.0:  # 板块平均涨幅<2%，不认为是热点
                    continue
                
                # 分类领涨/滞涨
                leading = [c['code'] for c in changes if c['change'] > 3.0]
                lagging = [c['code'] for c in changes if 0 < c['change'] < 2.0]
                
                # 查询板块新闻
                sector_news = self._query_sector_news(sector)
                avg_sentiment = self._calculate_sentiment(sector_news)
                
                # 计算机会评分
                opportunity_score = self._calculate_opportunity_score(
                    avg_change, len(leading), len(lagging), len(sector_news), avg_sentiment
                )
                
                sector_moves.append(SectorMove(
                    sector=sector,
                    move_pct=avg_change,
                    leading_stocks=leading,
                    lagging_stocks=lagging,
                    news_count=len(sector_news),
                    avg_sentiment=avg_sentiment,
                    opportunity_score=opportunity_score
                ))
            
            # 按机会评分排序
            sector_moves.sort(key=lambda x: x.opportunity_score, reverse=True)
            
        except Exception as e:
            logger.error(f"板块轮动检测失败: {e}")
        
        return sector_moves
    
    def _query_sector_news(self, sector: str, hours: int = 6) -> List[Dict]:
        """查询板块相关新闻"""
        cursor = self.conn.execute("""
            SELECT title, content, sentiment, impact_score
            FROM news_records
            WHERE (title LIKE ? OR content LIKE ?)
              AND created_at >= datetime('now', '-{} hours')
            ORDER BY impact_score DESC
        """.format(hours), (f"%{sector}%", f"%{sector}%"))
        
        return [{
            'title': row['title'],
            'sentiment': row['sentiment'],
            'impact': row['impact_score']
        } for row in cursor.fetchall()]
    
    def _calculate_sentiment(self, news_list: List[Dict]) -> float:
        """计算板块情绪分数"""
        if not news_list:
            return 0.0
        
        sentiment_map = {
            'positive': 1.0,
            'neutral': 0.0,
            'negative': -1.0
        }
        
        total_score = 0
        total_weight = 0
        
        for news in news_list:
            weight = news.get('impact', 50) / 100
            sentiment = sentiment_map.get(news.get('sentiment', 'neutral'), 0)
            total_score += sentiment * weight
            total_weight += weight
        
        return total_score / total_weight if total_weight > 0 else 0
    
    def _calculate_opportunity_score(self, avg_change: float, leading: int, 
                                    lagging: int, news_count: int, 
                                    sentiment: float) -> int:
        """计算板块机会评分"""
        score = 0
        
        # 涨幅评分 (0-30)
        score += min(avg_change * 10, 30)
        
        # 领涨股数量 (0-20)
        score += min(leading * 5, 20)
        
        # 滞涨股数量 (0-20) - 有补涨空间
        score += min(lagging * 10, 20)
        
        # 新闻热度 (0-15)
        score += min(news_count * 3, 15)
        
        # 情绪评分 (0-15)
        score += max(0, sentiment * 15)
        
        return min(int(score), 100)
    
    # ═══════════════════════════════════════════════════════════
    # B. 情绪极值预警
    # ═══════════════════════════════════════════════════════════
    
    def detect_emotion_extremes(self) -> List[EmotionExtreme]:
        """
        检测情绪极值
        
        逻辑:
        - 情绪 > 0.8: 过热，提示回调风险
        - 情绪 < -0.8: 过冷，提示反弹机会
        """
        extremes = []
        
        try:
            # 获取所有板块的情绪
            cursor = self.conn.execute("""
                SELECT DISTINCT sector FROM watchlist
            """)
            sectors = [row[0] for row in cursor.fetchall() if row[0]]
            
            for sector in sectors:
                news = self._query_sector_news(sector, hours=2)
                if len(news) < 3:  # 新闻太少，不判断
                    continue
                
                sentiment = self._calculate_sentiment(news)
                
                if sentiment > 0.8:
                    extremes.append(EmotionExtreme(
                        sector=sector,
                        emotion_type='overheated',
                        emotion_score=sentiment,
                        news_count=len(news),
                        warning=f"{sector}板块情绪过热，注意回调风险",
                        opportunity="等待回调后再介入"
                    ))
                elif sentiment < -0.8:
                    extremes.append(EmotionExtreme(
                        sector=sector,
                        emotion_type='oversold',
                        emotion_score=sentiment,
                        news_count=len(news),
                        warning=f"{sector}板块情绪过冷",
                        opportunity="或有反弹机会，关注企稳信号"
                    ))
        
        except Exception as e:
            logger.error(f"情绪极值检测失败: {e}")
        
        return extremes
    
    # ═══════════════════════════════════════════════════════════
    # C. 消息验证机制
    # ═══════════════════════════════════════════════════════════
    
    def verify_news_credibility(self, news_title: str, news_content: str = "") -> VerifiedNews:
        """
        验证新闻可信度
        
        逻辑:
        1. 检查是否有多个权威来源报道
        2. 检查内容一致性
        3. 检查来源可信度
        """
        try:
            # 提取关键词
            keywords = self._extract_keywords(news_title + " " + news_content)
            
            # 查询相似新闻
            similar_news = []
            for keyword in keywords[:3]:  # 取前3个关键词
                cursor = self.conn.execute("""
                    SELECT title, source, created_at
                    FROM news_records
                    WHERE title LIKE ?
                      AND created_at >= datetime('now', '-2 hours')
                    LIMIT 5
                """, (f"%{keyword}%",))
                
                similar_news.extend([{
                    'title': row['title'],
                    'source': row['source'],
                    'time': row['created_at']
                } for row in cursor.fetchall()])
            
            # 去重
            seen = set()
            unique_news = []
            for n in similar_news:
                if n['title'] not in seen:
                    seen.add(n['title'])
                    unique_news.append(n)
            
            # 分析来源
            sources = [n['source'] for n in unique_news]
            cross_sources = list(set(sources))
            
            # 可信度评分
            credibility = self._calculate_credibility(unique_news, cross_sources)
            
            # 验证状态
            if credibility >= 80:
                status = 'confirmed'
            elif credibility >= 50:
                status = 'unverified'
            else:
                status = 'disputed'
            
            # 影响评估
            impact = self._assess_impact(news_title, credibility, len(unique_news))
            
            return VerifiedNews(
                title=news_title,
                source=cross_sources[0] if cross_sources else 'unknown',
                credibility=credibility,
                verification_status=status,
                cross_sources=cross_sources,
                impact_assessment=impact
            )
            
        except Exception as e:
            logger.error(f"新闻验证失败: {e}")
            return VerifiedNews(
                title=news_title,
                source='unknown',
                credibility=50,
                verification_status='unverified',
                cross_sources=[],
                impact_assessment='无法验证'
            )
    
    def _extract_keywords(self, text: str) -> List[str]:
        """提取关键词"""
        # 简单实现：提取2-4字的中文词汇
        import re
        words = re.findall(r'[\u4e00-\u9fa5]{2,4}', text)
        
        # 过滤停用词
        stop_words = {'公司', '股份', '集团', '有限', '关于', '表示', '认为', '进行'}
        words = [w for w in words if w not in stop_words]
        
        # 统计频率
        from collections import Counter
        freq = Counter(words)
        
        return [w for w, c in freq.most_common(5)]
    
    def _calculate_credibility(self, news_list: List[Dict], sources: List[str]) -> int:
        """计算新闻可信度"""
        score = 50  # 基础分
        
        # 多源确认加分
        if len(sources) >= 3:
            score += 20
        elif len(sources) >= 2:
            score += 10
        
        # 权威来源加分
        authoritative = {'财联社', '华尔街见闻', '新华社', '央视新闻'}
        auth_count = len(set(sources) & authoritative)
        score += auth_count * 10
        
        # 报道数量加分
        if len(news_list) >= 5:
            score += 10
        elif len(news_list) >= 3:
            score += 5
        
        return min(score, 100)
    
    def _assess_impact(self, title: str, credibility: int, news_count: int) -> str:
        """评估新闻影响"""
        if credibility >= 80 and news_count >= 3:
            return "高可信度，多源确认，影响较大"
        elif credibility >= 60:
            return "可信度较高，建议关注"
        elif credibility >= 40:
            return "可信度一般，需进一步验证"
        else:
            return "可信度低，谨慎对待"
    
    # ═══════════════════════════════════════════════════════════
    # 综合报告生成
    # ═══════════════════════════════════════════════════════════
    
    def generate_intelligence_report(self) -> str:
        """生成智能推理报告"""
        
        report = []
        report.append("=" * 70)
        report.append("🧠 智能推理引擎报告")
        report.append("=" * 70)
        report.append(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        report.append("")
        
        # A. 板块轮动
        report.append("【板块轮动机会】")
        sector_moves = self.detect_sector_rotation()
        if sector_moves:
            for move in sector_moves[:3]:  # 只显示前3
                emoji = "🔥" if move.opportunity_score >= 70 else "📈"
                report.append(f"\n  {emoji} {move.sector}板块")
                report.append(f"     平均涨幅: +{move.move_pct:.2f}%")
                report.append(f"     领涨股: {len(move.leading_stocks)}只")
                if move.lagging_stocks:
                    report.append(f"     滞涨股(机会): {len(move.lagging_stocks)}只")
                    # 显示具体股票
                    for code in move.lagging_stocks[:2]:
                        config = get_stock_config(code)
                        report.append(f"       → {config.name}({code})")
                report.append(f"     机会评分: {move.opportunity_score}/100")
        else:
            report.append("  暂无显著板块轮动机会")
        
        report.append("")
        
        # B. 情绪极值
        report.append("【情绪极值预警】")
        extremes = self.detect_emotion_extremes()
        if extremes:
            for ex in extremes:
                emoji = "⚠️" if ex.emotion_type == 'overheated' else "💎"
                report.append(f"\n  {emoji} {ex.sector}板块")
                report.append(f"     情绪状态: {'过热' if ex.emotion_type == 'overheated' else '过冷'}")
                report.append(f"     情绪分数: {ex.emotion_score:.2f}")
                report.append(f"     预警: {ex.warning}")
                report.append(f"     机会: {ex.opportunity}")
        else:
            report.append("  暂无情绪极值")
        
        report.append("")
        
        # C. 消息验证
        report.append("【重要消息验证】")
        # 获取最近的高影响力新闻
        cursor = self.conn.execute("""
            SELECT title, source, impact_score
            FROM news_records
            WHERE impact_score >= 70
              AND created_at >= datetime('now', '-2 hours')
            ORDER BY impact_score DESC
            LIMIT 3
        """)
        
        high_impact_news = cursor.fetchall()
        if high_impact_news:
            for row in high_impact_news:
                verified = self.verify_news_credibility(row['title'])
                status_emoji = {
                    'confirmed': '✅',
                    'unverified': '⏳',
                    'disputed': '❓'
                }.get(verified.verification_status, '⏳')
                
                report.append(f"\n  {status_emoji} {row['title'][:30]}...")
                report.append(f"     来源: {row['source']}")
                report.append(f"     可信度: {verified.credibility}%")
                report.append(f"     验证状态: {verified.verification_status}")
                report.append(f"     交叉来源: {', '.join(verified.cross_sources[:3])}")
                report.append(f"     影响评估: {verified.impact_assessment}")
        else:
            report.append("  暂无高影响力新闻")
        
        report.append("")
        report.append("=" * 70)
        
        return "\n".join(report)


# 全局实例
_engine = None

def get_intelligence_engine() -> IntelligenceEngine:
    """获取全局引擎实例"""
    global _engine
    if _engine is None:
        _engine = IntelligenceEngine()
    return _engine


if __name__ == '__main__':
    engine = IntelligenceEngine()
    print(engine.generate_intelligence_report())
    engine.close()
