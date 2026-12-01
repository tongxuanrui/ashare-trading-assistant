#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻驱动策略分析器
整合新闻模块到交易决策中
"""

import sys
sys.path.insert(0, '.')

import json
import sqlite3
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass
from core.database import DB_PATH, get_current_holdings, get_watchlist_codes
from core.feishu_bot import send_text_message


@dataclass
class NewsImpact:
    """新闻影响分析"""
    news_id: int
    title: str
    content: str
    source: str
    impact_score: int
    related_stocks: str
    sentiment: str  # positive/negative/neutral
    sector_impact: Dict[str, str]  # 板块影响
    trading_signal: str  # buy/sell/hold/watch
    confidence: int  # 0-100
    analysis: str  # 分析结论


class NewsDrivenAnalyzer:
    """新闻驱动分析器"""
    
    # 板块关键词映射
    SECTOR_KEYWORDS = {
        '石油': ['伊朗', 'OPEC', '原油', '油价', '石油出口', '和谈'],
        '煤炭': ['煤价', '动力煤', '焦煤', '煤矿', '进口煤'],
        'AI算力': ['算力', 'AI芯片', '服务器', '数据中心', '大模型', '英伟达'],
        '半导体': ['芯片', '光刻机', '晶圆', '代工', 'EDA', '制裁'],
        '机器人': ['人形机器人', '减速器', '伺服电机', '特斯拉机器人'],
        '稀土': ['稀土', '永磁', '镨钕', '配额', '出口管制'],
        '有色': ['铜', '铝', '锌', '镍', '锂', '大宗商品', '期货'],
        '锂矿': ['碳酸锂', '锂价', '锂矿', '盐湖提锂', '宁德时代'],
        '银行': ['降准', '降息', 'LPR', '净息差'],
        '地产': ['限购', '房贷', '房企', '土拍', '保交楼'],
        '汽车': ['新能源车', '销量', '比亚迪', '特斯拉', '价格战'],
        '医药': ['集采', '创新药', '医保', 'CXO'],
        '军工': ['军费', '装备', '航母', '导弹', '台海'],
        '农业': ['粮食', '猪肉', '种业', '转基因', '一号文件'],
    }
    
    # 股票-板块映射
    STOCK_SECTOR_MAP = {
        '000762.SZ': ['锂矿', '有色'],
        '600010.SH': ['钢铁'],
        '002261.SZ': ['AI算力'],
        '600206.SH': ['稀土', '有色'],
        '600536.SH': ['软件', 'AI算力'],
        '603019.SH': ['AI算力', '半导体'],
        '002896.SZ': ['机器人'],
        '601899.SH': ['有色'],
        '600595.SH': ['有色'],
        '300170.SZ': ['软件'],
    }
    
    def __init__(self):
        self.conn = sqlite3.connect(DB_PATH)
        self.conn.row_factory = sqlite3.Row
    
    def analyze_news_for_stock(self, ts_code: str, hours: int = 24) -> List[NewsImpact]:
        """分析特定股票相关的新闻影响"""
        impacts = []
        
        # 获取股票名称和所属板块
        stock_name = self._get_stock_name(ts_code)
        sectors = self.STOCK_SECTOR_MAP.get(ts_code, [])
        
        # 查询相关新闻
        cursor = self.conn.execute("""
            SELECT * FROM news_records 
            WHERE created_at >= datetime('now', '-{} hours')
            AND (title LIKE ? OR content LIKE ? OR related_stocks LIKE ?)
            AND impact_score >= 50
            ORDER BY impact_score DESC, created_at DESC
            LIMIT 20
        """.format(hours), (f'%{stock_name}%', f'%{stock_name}%', f'%{ts_code}%'))
        
        for row in cursor.fetchall():
            impact = self._analyze_single_news(dict(row), ts_code, sectors)
            if impact:
                impacts.append(impact)
        
        return impacts
    
    def _get_stock_name(self, ts_code: str) -> str:
        """获取股票名称"""
        name_map = {
            '000762.SZ': '西藏矿业',
            '600010.SH': '包钢股份',
            '002261.SZ': '拓维信息',
            '600206.SH': '有研新材',
            '600536.SH': '中国软件',
            '603019.SH': '中科曙光',
            '002896.SZ': '中大力德',
            '601899.SH': '紫金矿业',
            '600595.SH': '中孚实业',
            '300170.SZ': '汉得信息',
        }
        return name_map.get(ts_code, ts_code)
    
    def _analyze_single_news(self, news: Dict, ts_code: str, sectors: List[str]) -> Optional[NewsImpact]:
        """分析单条新闻的影响"""
        title = news.get('title', '')
        content = news.get('content', '')
        full_text = title + ' ' + content
        
        # 判断情绪
        sentiment = self._judge_sentiment(full_text)
        
        # 判断板块影响
        sector_impact = {}
        for sector in sectors:
            if sector in self.SECTOR_KEYWORDS:
                keywords = self.SECTOR_KEYWORDS[sector]
                if any(kw in full_text for kw in keywords):
                    sector_impact[sector] = 'positive' if sentiment == 'positive' else 'negative' if sentiment == 'negative' else 'neutral'
        
        # 生成交易信号
        signal, confidence, analysis = self._generate_signal(
            news.get('impact_score', 50),
            sentiment,
            sector_impact,
            full_text
        )
        
        return NewsImpact(
            news_id=news.get('id'),
            title=title,
            content=content[:200] + '...' if len(content) > 200 else content,
            source=news.get('source', '未知'),
            impact_score=news.get('impact_score', 50),
            related_stocks=news.get('related_stocks', ''),
            sentiment=sentiment,
            sector_impact=sector_impact,
            trading_signal=signal,
            confidence=confidence,
            analysis=analysis
        )
    
    def _judge_sentiment(self, text: str) -> str:
        """判断新闻情绪"""
        positive_words = ['利好', '上涨', '突破', '增长', '超预期', '订单', '合作', '政策支持', '减产', '限产']
        negative_words = ['利空', '下跌', '跌破', '下滑', '亏损', '减持', '解禁', '监管', '调查', '过剩']
        
        p_count = sum(1 for w in positive_words if w in text)
        n_count = sum(1 for w in negative_words if w in text)
        
        if p_count > n_count:
            return 'positive'
        elif n_count > p_count:
            return 'negative'
        return 'neutral'
    
    def _generate_signal(self, impact_score: int, sentiment: str, 
                        sector_impact: Dict, text: str) -> Tuple[str, int, str]:
        """生成交易信号"""
        
        # 高影响力 + 正面情绪 = 买入信号
        if impact_score >= 70 and sentiment == 'positive':
            return 'buy', min(90, impact_score), f'高影响力({impact_score})正面新闻，建议关注买入机会'
        
        # 高影响力 + 负面情绪 = 卖出/回避信号
        if impact_score >= 70 and sentiment == 'negative':
            return 'sell', min(90, impact_score), f'高影响力({impact_score})负面新闻，建议减仓回避'
        
        # 中等影响力 = 观望
        if impact_score >= 50:
            return 'watch', min(70, impact_score), f'中等影响力({impact_score})新闻，建议观望'
        
        return 'hold', 50, '影响力较低，暂不影响决策'
    
    def check_watchlist_news(self) -> Dict[str, List[NewsImpact]]:
        """检查监控股票池的所有新闻影响"""
        watchlist = get_watchlist_codes()
        holdings = get_current_holdings()
        all_stocks = list(set(watchlist + list(holdings.keys())))
        
        results = {}
        for ts_code in all_stocks:
            impacts = self.analyze_news_for_stock(ts_code)
            if impacts:
                results[ts_code] = impacts
        
        return results
    
    def generate_news_driven_report(self) -> str:
        """生成新闻驱动分析报告"""
        results = self.check_watchlist_news()
        
        if not results:
            return "📰 新闻驱动分析\n━━━━━━━━━━━━━━━━━━━━━\n今日无高影响力新闻涉及监控股票池\n"
        
        report = "📰 新闻驱动分析报告\n━━━━━━━━━━━━━━━━━━━━━\n\n"
        
        for ts_code, impacts in results.items():
            stock_name = self._get_stock_name(ts_code)
            report += f"【{stock_name} ({ts_code})】\n"
            
            # 汇总信号
            signals = [i.trading_signal for i in impacts]
            if 'sell' in signals:
                report += "⚠️ 整体信号: 减仓/回避\n"
            elif 'buy' in signals:
                report += "💡 整体信号: 关注买入\n"
            elif 'watch' in signals:
                report += "👀 整体信号: 观望\n"
            else:
                report += "➡️ 整体信号: 持有\n"
            
            # 详细新闻
            for impact in impacts[:3]:  # 最多显示3条
                emoji = "🔴" if impact.impact_score >= 70 else "🟠" if impact.impact_score >= 50 else "🟡"
                report += f"  {emoji} [{impact.source}] {impact.title[:25]}...\n"
                report += f"     影响力:{impact.impact_score} | 情绪:{impact.sentiment} | 信号:{impact.trading_signal}\n"
                report += f"     💬 {impact.analysis}\n"
            
            report += "\n"
        
        report += "━━━━━━━━━━━━━━━━━━━━━"
        return report
    
    def close(self):
        """关闭连接"""
        self.conn.close()


def main():
    """测试运行"""
    analyzer = NewsDrivenAnalyzer()
    try:
        report = analyzer.generate_news_driven_report()
        print(report)
        
        # 推送到飞书
        send_text_message(report)
        print("\n✅ 报告已推送到飞书")
    finally:
        analyzer.close()


if __name__ == '__main__':
    main()
