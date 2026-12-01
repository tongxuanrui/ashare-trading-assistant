#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
异动侦探Agent - 股票异动自动调查

改造记录 2026-05-22:
- 实现真实的量比计算（原为固定1.0）
- 量比 = 今日累计成交量 / (近5日平均成交量 × 当日已交易时间比例)
"""

import sys
sys.path.insert(0, '.')

import logging
import re
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass

from core.database import get_conn
from config.stock_strategy_table import get_stock_config

logger = logging.getLogger(__name__)


@dataclass
class AbnormalSignal:
    """异动信号"""
    ts_code: str
    name: str
    change_pct: float  # 涨跌幅
    volume_ratio: float  # 量比
    price: float
    prev_price: float
    signal_type: str  # 'surge'(大涨) / 'plunge'(大跌) / 'volume_spike'(放量)
    timestamp: datetime


@dataclass
class InvestigationResult:
    """调查结果"""
    signal: AbnormalSignal
    news_found: List[Dict]  # 相关新闻
    search_results: List[str]  # 搜索结果
    root_cause: str  # 根本原因
    confidence: int  # 置信度 0-100
    trading_implication: str  # 交易启示


class AbnormalMoveInvestigator:
    """异动调查Agent"""
    
    # 异动阈值
    SURGE_THRESHOLD = 3.0  # 大涨阈值 3%
    PLUNGE_THRESHOLD = -3.0  # 大跌阈值 -3%
    VOLUME_RATIO_THRESHOLD = 2.0  # 量比阈值
    
    def __init__(self):
        self.conn = get_conn()
    
    def close(self):
        if self.conn:
            self.conn.close()
    
    def _calc_volume_ratio(self, ts_code: str, today_vol: float) -> float:
        """计算真实量比
        
        量比 = 今日累计成交量 / (近5日平均成交量 × 当日已交易时间比例)
        
        Args:
            ts_code: 股票代码
            today_vol: 今日实时成交量
            
        Returns:
            量比值，数据不足时返回1.0
        """
        try:
            from core.tushare_client import get_client
            ts = get_client()
            
            # 获取近5个交易日成交量
            end = datetime.now().strftime('%Y%m%d')
            start = (datetime.now() - timedelta(days=10)).strftime('%Y%m%d')
            suffix = '.SZ' if ts_code.startswith(('0', '3')) else '.SH'
            
            df = ts.daily(ts_code=f"{ts_code}{suffix}", start_date=start, end_date=end)
            if df is None or df.empty or len(df) < 5:
                logger.warning(f"{ts_code} 历史成交量数据不足，量比回退到1.0")
                return 1.0
            
            df = df.sort_values('trade_date')
            # 取最近5个交易日（不含今日）
            prev_vols = df['vol'].astype(float).tail(5).tolist()
            if len(prev_vols) < 5:
                logger.warning(f"{ts_code} 历史成交量不足5日，量比回退到1.0")
                return 1.0
            
            avg_vol_5 = sum(prev_vols) / len(prev_vols)
            if avg_vol_5 <= 0:
                return 1.0
            
            # 计算当日已交易时间比例
            now = datetime.now()
            market_open_am = now.replace(hour=9, minute=30, second=0, microsecond=0)
            market_close_am = now.replace(hour=11, minute=30, second=0, microsecond=0)
            market_open_pm = now.replace(hour=13, minute=0, second=0, microsecond=0)
            market_close_pm = now.replace(hour=15, minute=0, second=0, microsecond=0)
            
            total_trading_seconds = 4 * 3600  # 4小时 = 14400秒
            
            if now < market_open_am:
                elapsed = 0
            elif now <= market_close_am:
                elapsed = (now - market_open_am).total_seconds()
            elif now < market_open_pm:
                elapsed = (market_close_am - market_open_am).total_seconds()
            elif now <= market_close_pm:
                elapsed = (market_close_am - market_open_am).total_seconds() + (now - market_open_pm).total_seconds()
            else:
                elapsed = total_trading_seconds
            
            time_ratio = max(elapsed / total_trading_seconds, 0.01)
            
            # 量比计算
            volume_ratio = today_vol / (avg_vol_5 * time_ratio)
            
            logger.debug(f"{ts_code} 量比计算: 今日量={today_vol:.0f}, 5日均量={avg_vol_5:.0f}, "
                        f"时间比例={time_ratio:.2f}, 量比={volume_ratio:.2f}")
            return round(volume_ratio, 2)
            
        except Exception as e:
            logger.warning(f"{ts_code} 量比计算异常: {e}，回退到1.0")
            return 1.0
    
    def detect_abnormal_moves(self, watchlist: List[str]) -> List[AbnormalSignal]:
        """
        检测股票异动 - 使用实时数据接口
        
        Args:
            watchlist: 监控股票列表
            
        Returns:
            异动信号列表
        """
        signals = []
        
        try:
            # 使用实时接口获取数据
            from core.tushare_client import get_client
            
            ts = get_client()
            
            for ts_code in watchlist:
                try:
                    # 获取实时行情
                    df = ts.rt_k(ts_code=ts_code)
                    if df is None or df.empty:
                        continue
                    
                    row = df.iloc[0]
                    price = float(row.get('close', 0))
                    pre_close = float(row.get('pre_close', price))
                    today_vol = float(row.get('vol', 0))
                    
                    if price == 0 or pre_close == 0:
                        continue
                    
                    change_pct = (price - pre_close) / pre_close * 100
                    
                    # 计算真实量比
                    volume_ratio = self._calc_volume_ratio(ts_code, today_vol)
                    
                    config = get_stock_config(ts_code)
                    
                    # 判断异动类型
                    signal_type = None
                    if change_pct >= self.SURGE_THRESHOLD:
                        signal_type = 'surge'
                    elif change_pct <= self.PLUNGE_THRESHOLD:
                        signal_type = 'plunge'
                    
                    if signal_type:
                        signals.append(AbnormalSignal(
                            ts_code=ts_code,
                            name=config.name,
                            change_pct=change_pct,
                            volume_ratio=volume_ratio,
                            price=price,
                            prev_price=pre_close,
                            signal_type=signal_type,
                            timestamp=datetime.now()
                        ))
                        
                except Exception as e:
                    logger.warning(f"检测 {ts_code} 异动失败: {e}")
                    continue
                    
        except Exception as e:
            logger.error(f"异动检测失败: {e}")
        
        return signals
    
    def query_news_for_stock(self, ts_code: str, hours: int = 6) -> List[Dict]:
        """
        查询股票相关新闻
        
        Args:
            ts_code: 股票代码
            hours: 查询最近几小时的新闻
            
        Returns:
            相关新闻列表
        """
        config = get_stock_config(ts_code)
        
        # 构建关键词匹配
        keywords = [config.name, config.sector]
        if config.concept_keywords:
            keywords.extend(config.concept_keywords)
        
        keyword_pattern = '|'.join([f"%{k}%" for k in keywords])
        
        cursor = self.conn.execute("""
            SELECT title, content, impact_score, sentiment, source, created_at
            FROM news_records
            WHERE (title LIKE ? OR content LIKE ? OR related_stocks LIKE ?)
              AND created_at >= datetime('now', '-{} hours')
            ORDER BY impact_score DESC, created_at DESC
            LIMIT 10
        """.format(hours), (keyword_pattern, keyword_pattern, f"%{ts_code}%"))
        
        news_list = []
        for row in cursor.fetchall():
            news_list.append({
                'title': row['title'],
                'content': row['content'][:200] if row['content'] else '',
                'impact_score': row['impact_score'],
                'sentiment': row['sentiment'],
                'source': row['source'],
                'time': row['created_at']
            })
        
        return news_list
    
    def search_web_for_context(self, ts_code: str, signal_type: str) -> List[str]:
        """
        使用阿里百炼搜索验证
        
        Args:
            ts_code: 股票代码
            signal_type: 异动类型
            
        Returns:
            搜索结果摘要
        """
        config = get_stock_config(ts_code)
        
        # 构建搜索查询
        if signal_type == 'surge':
            query = f"{config.name} {config.sector} 大涨 原因 利好"
        elif signal_type == 'plunge':
            query = f"{config.name} {config.sector} 大跌 原因 利空"
        else:
            query = f"{config.name} {config.sector} 最新消息"
        
        try:
            # 调用阿里百炼搜索
            from skills.multi_search_engine.multi_search import search
            
            results = search(
                query=query,
                engines=['baidu', 'wechat', 'toutiao'],
                limit=5
            )
            
            summaries = []
            for r in results[:3]:
                if 'title' in r:
                    summaries.append(f"[{r.get('source', '未知')}] {r['title']}")
            
            return summaries
            
        except Exception as e:
            logger.error(f"搜索失败: {e}")
            return []
    
    def analyze_root_cause(self, signal: AbnormalSignal, 
                          news: List[Dict], 
                          search_results: List[str]) -> Tuple[str, int, str]:
        """
        分析异动根本原因
        
        Returns:
            (根本原因, 置信度, 交易启示)
        """
        config = get_stock_config(signal.ts_code)
        
        # 1. 检查是否有直接相关的高影响力新闻
        high_impact_news = [n for n in news if n.get('impact_score', 0) >= 70]
        
        if high_impact_news:
            # 有明确新闻驱动
            top_news = high_impact_news[0]
            sentiment = top_news.get('sentiment', 'neutral')
            
            if signal.signal_type == 'surge' and sentiment == 'positive':
                return (
                    f"新闻驱动: {top_news['title'][:30]}...",
                    85,
                    f"利好确认，但注意{config.take_profit}%止盈位"
                )
            elif signal.signal_type == 'plunge' and sentiment == 'negative':
                return (
                    f"利空消息: {top_news['title'][:30]}...",
                    85,
                    f"风险释放，关注{config.stop_loss}%止损位"
                )
        
        # 2. 检查板块联动
        sector_news = [n for n in news if config.sector in n.get('title', '')]
        if sector_news:
            return (
                f"板块联动: {config.sector}板块异动",
                70,
                "板块效应，观察持续性"
            )
        
        # 3. 检查技术面突破 + 量比配合
        if signal.signal_type == 'surge' and signal.change_pct > 5:
            if signal.volume_ratio >= 2.0:
                return (
                    "技术突破: 放量大涨，量比%.1f，可能突破关键阻力位" % signal.volume_ratio,
                    65,
                    "量价配合良好，技术派入场，注意分批止盈"
                )
            else:
                return (
                    "技术突破: 大涨但量比%.1f，量能配合一般" % signal.volume_ratio,
                    55,
                    "涨幅可观但量能不足，注意回调风险"
                )
        
        # 4. 无明显原因
        if signal.signal_type == 'surge':
            return (
                "原因不明: 暂无明确消息面支撑",
                40,
                "谨慎追高，等待消息确认"
            )
        else:
            return (
                "原因不明: 可能技术性调整",
                40,
                "观察支撑，不盲目割肉"
            )
    
    def investigate(self, ts_code: str) -> Optional[InvestigationResult]:
        """
        调查单只股票异动
        
        Args:
            ts_code: 股票代码
            
        Returns:
            调查结果
        """
        # 检测异动
        signals = self.detect_abnormal_moves([ts_code])
        if not signals:
            return None
        
        signal = signals[0]
        
        # 查询新闻
        news = self.query_news_for_stock(ts_code)
        
        # 网络搜索
        search_results = self.search_web_for_context(ts_code, signal.signal_type)
        
        # 分析原因
        root_cause, confidence, implication = self.analyze_root_cause(
            signal, news, search_results
        )
        
        return InvestigationResult(
            signal=signal,
            news_found=news,
            search_results=search_results,
            root_cause=root_cause,
            confidence=confidence,
            trading_implication=implication
        )
    
    def generate_alert(self, result: InvestigationResult) -> str:
        """生成异动预警报告"""
        signal = result.signal
        
        emoji_map = {
            'surge': '🚀',
            'plunge': '💥',
            'volume_spike': '📊'
        }
        
        change_emoji = '📈' if signal.change_pct > 0 else '📉'
        
        # 量比emoji
        if signal.volume_ratio >= 3:
            vol_emoji = '🔥🔥'
        elif signal.volume_ratio >= 2:
            vol_emoji = '🔥'
        elif signal.volume_ratio >= 1:
            vol_emoji = '✓'
        else:
            vol_emoji = '❄️'
        
        report = f"""
{emoji_map.get(signal.signal_type, '⚡')} 【异动侦探】{signal.name} 异动调查
{'='*60}

【异动概况】
  现价: ¥{signal.price:.2f} ({signal.change_pct:+.2f}%) {change_emoji}
  量比: {signal.volume_ratio:.2f}x {vol_emoji}
  时间: {signal.timestamp.strftime('%H:%M')}

【根因分析】 (置信度: {result.confidence}%)
  {result.root_cause}

【相关新闻】"""
        
        if result.news_found:
            for i, news in enumerate(result.news_found[:3], 1):
                impact = '🔴' if news['impact_score'] >= 70 else '🟠' if news['impact_score'] >= 50 else '🔵'
                report += f"\n  {i}. {impact} [{news['source']}] {news['title'][:35]}..."
        else:
            report += "\n  暂无相关新闻"
        
        if result.search_results:
            report += "\n\n【网络验证】"
            for sr in result.search_results[:2]:
                report += f"\n  • {sr[:50]}..."
        
        report += f"""

【交易启示】
  💡 {result.trading_implication}

{'='*60}
"""
        return report
    
    def scan_and_alert(self, watchlist: List[str]) -> List[str]:
        """
        扫描监控列表并生成异动预警
        
        Returns:
            预警消息列表
        """
        alerts = []
        
        # 检测所有异动
        signals = self.detect_abnormal_moves(watchlist)
        
        for signal in signals:
            # 只处理显著的异动
            if abs(signal.change_pct) < 2.0:
                continue
            
            # 调查原因
            result = self.investigate(signal.ts_code)
            if result:
                alert = self.generate_alert(result)
                alerts.append(alert)
        
        return alerts


# 全局实例
_investigator = None

def get_investigator() -> AbnormalMoveInvestigator:
    """获取全局调查器实例"""
    global _investigator
    if _investigator is None:
        _investigator = AbnormalMoveInvestigator()
    return _investigator


if __name__ == '__main__':
    # 测试
    from core.database import get_watchlist_codes
    
    watchlist = get_watchlist_codes()
    investigator = AbnormalMoveInvestigator()
    
    print("开始扫描异动...")
    alerts = investigator.scan_and_alert(watchlist)
    
    for alert in alerts:
        print(alert)
    
    if not alerts:
        print("未发现显著异动")
    
    investigator.close()
