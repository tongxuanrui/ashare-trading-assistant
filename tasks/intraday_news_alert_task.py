#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
盘中新闻预警任务
当股票大涨/大跌时，自动分析新闻影响并推送
"""

import sys
sys.path.insert(0, '.')

from datetime import datetime
from typing import Dict, List
from core.database import get_current_holdings, get_watchlist_codes
from core.feishu_bot import send_text_message
from agents.news_driven_analyzer import NewsDrivenAnalyzer


def check_intraday_news_alerts():
    """
    盘中新闻预警检查
    每次心跳调用，检查是否有高影响力新闻涉及持仓/监控股
    """
    analyzer = NewsDrivenAnalyzer()
    
    try:
        # 获取新闻影响分析
        results = analyzer.check_watchlist_news()
        
        if not results:
            return None
        
        # 筛选高优先级预警
        alerts = []
        for ts_code, impacts in results.items():
            # 查找买入或卖出信号
            for impact in impacts:
                if impact.trading_signal in ['buy', 'sell'] and impact.confidence >= 70:
                    alerts.append({
                        'ts_code': ts_code,
                        'stock_name': analyzer._get_stock_name(ts_code),
                        'signal': impact.trading_signal,
                        'title': impact.title,
                        'source': impact.source,
                        'impact_score': impact.impact_score,
                        'analysis': impact.analysis
                    })
        
        if not alerts:
            return None
        
        # 生成预警消息
        msg = "🚨 新闻驱动预警\n━━━━━━━━━━━━━━━━━━━━━\n\n"
        
        for alert in alerts:
            emoji = "💡" if alert['signal'] == 'buy' else "⚠️"
            msg += f"{emoji} 【{alert['stock_name']}】\n"
            msg += f"   信号: {'关注买入' if alert['signal'] == 'buy' else '建议减仓'}\n"
            msg += f"   新闻: [{alert['source']}] {alert['title'][:30]}...\n"
            msg += f"   影响力: {alert['impact_score']}/100\n"
            msg += f"   💬 {alert['analysis']}\n\n"
        
        msg += "━━━━━━━━━━━━━━━━━━━━━"
        
        return msg
        
    finally:
        analyzer.close()


def main():
    """测试运行"""
    print("检查盘中新闻预警...")
    alert = check_intraday_news_alerts()
    
    if alert:
        print(alert)
        send_text_message(alert)
        print("\n✅ 预警已推送")
    else:
        print("暂无高优先级新闻预警")


if __name__ == '__main__':
    main()
