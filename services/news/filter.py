"""
新闻过滤器

基于规则过滤新闻，决定是否需要推送
"""

import logging
from datetime import datetime, timedelta
from typing import List, Dict, Set, Optional

from services.news.base import CrawlerResult
from core.database import get_current_holdings, get_watchlist_codes

logger = logging.getLogger(__name__)


class NewsFilter:
    """
    新闻过滤器
    
    过滤规则：
    1. 去重：相同ID的新闻不重复推送
    2. 时间：只推送最近N小时的新闻
    3. 相关性：只推送涉及持仓股/监控池/高影响的新闻
    4. 分数：影响力评分达到阈值才推送
    """
    
    def __init__(self):
        self.pushed_ids: Set[str] = set()  # 已推送的新闻ID
        self.time_window_hours: int = 24   # 时间窗口
        self.min_impact_score: int = 60    # 最低影响力分数
        
        # 加载持仓和监控池
        self._refresh_watchlist()
    
    def _refresh_watchlist(self):
        """刷新关注列表"""
        try:
            # 持仓股
            holdings = get_current_holdings()
            self.holding_codes: Set[str] = set(holdings.keys())
            
            # 监控池
            watchlist = get_watchlist_codes()
            self.watchlist_codes: Set[str] = set(watchlist)
            
            # 合并
            self.all_codes = self.holding_codes | self.watchlist_codes
            
            logger.info(f"关注列表: 持仓{len(self.holding_codes)}只, 监控{len(self.watchlist_codes)}只")
            
        except Exception as e:
            logger.warning(f"刷新关注列表失败: {e}")
            self.holding_codes = set()
            self.watchlist_codes = set()
            self.all_codes = set()
    
    def filter(self, results: List[CrawlerResult]) -> List[CrawlerResult]:
        """
        过滤新闻
        
        Args:
            results: 原始新闻列表
            
        Returns:
            过滤后的新闻列表（已排序，重要的在前）
        """
        filtered = []
        
        for result in results:
            # 1. 去重检查
            if result.id in self.pushed_ids:
                continue
            
            # 2. 时间检查
            if not self._is_in_time_window(result):
                continue
            
            # 3. 相关性检查
            relevance = self._check_relevance(result)
            
            # 4. 分数检查（持仓股放宽要求）
            if not self._check_score(result, relevance):
                continue
            
            # 通过过滤
            filtered.append(result)
        
        # 按影响力排序
        filtered.sort(key=lambda x: x.impact_score, reverse=True)
        
        logger.info(f"过滤: {len(results)} -> {len(filtered)}")
        return filtered
    
    def _is_in_time_window(self, result: CrawlerResult) -> bool:
        """检查是否在时间窗口内"""
        if not result.publish_time:
            return True
        
        cutoff = datetime.now() - timedelta(hours=self.time_window_hours)
        return result.publish_time >= cutoff
    
    def _check_relevance(self, result: CrawlerResult) -> Dict[str, bool]:
        """
        检查相关性
        
        Returns:
            {
                'is_holding': 是否持仓股,
                'is_watchlist': 是否监控池,
                'is_policy': 是否政策类,
                'is_high_impact': 是否高影响,
            }
        """
        # 是否涉及持仓股
        is_holding = bool(result.stock_codes & self.holding_codes)
        
        # 是否涉及监控池
        is_watchlist = bool(result.stock_codes & self.watchlist_codes)
        
        # 是否政策类
        is_policy = '政策' in result.tags
        
        # 是否高影响（重大事件）
        is_high_impact = any(tag in result.tags for tag in ['并购', '业绩', '重大合同'])
        
        return {
            'is_holding': is_holding,
            'is_watchlist': is_watchlist,
            'is_policy': is_policy,
            'is_high_impact': is_high_impact,
        }
    
    def _check_score(self, result: CrawlerResult, relevance: Dict) -> bool:
        """检查分数是否达标"""
        # 持仓股：降低门槛
        if relevance['is_holding']:
            return result.impact_score >= 40
        
        # 监控池：正常门槛
        if relevance['is_watchlist']:
            return result.impact_score >= self.min_impact_score
        
        # 政策类：正常门槛
        if relevance['is_policy']:
            return result.impact_score >= self.min_impact_score
        
        # 其他：提高门槛
        return result.impact_score >= 75
    
    def mark_pushed(self, results: List[CrawlerResult]):
        """标记为已推送"""
        for result in results:
            self.pushed_ids.add(result.id)
        logger.info(f"已标记 {len(results)} 条为已推送")
    
    def clear_old_pushed(self, hours: int = 48):
        """清理旧的已推送记录（防止内存无限增长）"""
        # 实际实现可以基于时间戳清理
        # 简化版：超过一定数量就清空
        if len(self.pushed_ids) > 10000:
            self.pushed_ids.clear()
            logger.info("已清空推送记录")
    
    def get_push_message(self, results: List[CrawlerResult]) -> str:
        """
        生成推送消息（飞书格式）
        
        格式：
        📰 新闻速递（X条）
        ━━━━━━━━━━━━━━━━━━━━
        【持仓相关】
        • 股票名 新闻标题... [来源]
        
        【监控池相关】
        • ...
        
        【政策/热点】
        • ...
        """
        if not results:
            return ""
        
        # 分类
        holding_news = []
        watchlist_news = []
        policy_news = []
        other_news = []
        
        for r in results:
            if r.stock_codes & self.holding_codes:
                holding_news.append(r)
            elif r.stock_codes & self.watchlist_codes:
                watchlist_news.append(r)
            elif '政策' in r.tags:
                policy_news.append(r)
            else:
                other_news.append(r)
        
        lines = [f"📰 新闻速递（{len(results)}条）", "━" * 20]
        
        # 持仓相关（最重要）
        if holding_news:
            lines.append("\n🔴 持仓相关")
            for r in holding_news[:3]:
                codes = ','.join(r.stock_codes)[:15]
                sentiment = "📈" if r.sentiment == 'positive' else "📉" if r.sentiment == 'negative' else "➖"
                lines.append(f"  {sentiment} {codes} {r.title[:30]}... [{r.source}]")
        
        # 监控池相关
        if watchlist_news:
            lines.append("\n🟡 监控池相关")
            for r in watchlist_news[:2]:
                codes = ','.join(r.stock_codes)[:15]
                lines.append(f"  • {codes} {r.title[:25]}...")
        
        # 政策/热点
        if policy_news:
            lines.append("\n📢 政策/热点")
            for r in policy_news[:2]:
                lines.append(f"  • {r.title[:30]}...")
        
        return '\n'.join(lines)
