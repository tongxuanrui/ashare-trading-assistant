#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻推送独立调度器

从心跳系统分离，独立运行
每15分钟检查并推送高影响力新闻
"""

import sys
sys.path.insert(0, '.')

import logging
from datetime import datetime
from typing import Tuple, Any, List, Dict

from core.database import get_recent_news, get_current_holdings, get_watchlist_codes, get_conn
from core.feishu_bot import send_card_batch
from core.trade_calendar import is_trade_day
from services.news.push_config import is_high_impact_news, is_stock_related_news, get_push_targets, PushTargetType
from services.news.sector_hotspot import detect_sector_hotspot, format_hotspot_alert

logger = logging.getLogger("news.scheduler")


def check_and_push_news() -> Tuple[bool, Dict]:
    """
    检查并推送新闻
    
    逻辑：
    1. 查询 is_pushed=0 且 impact_score>=60 的新闻
    2. 过滤高影响股价且涉及持仓/监控股
    3. 取前3条聚合推送
    4. 标记 is_pushed=1
    
    Returns:
        (success, result_dict)
    """
    try:
        # 检查是否为交易日
        trade_day = is_trade_day()
        
        # 从数据库获取最近2小时内的新闻
        recent_news = get_recent_news(hours=2, limit=50)
        
        if not recent_news:
            return True, {'pushed_count': 0, 'reason': 'no_news'}
        
        # 获取持仓和监控股
        holdings_dict = get_current_holdings()
        watchlist = get_watchlist_codes()
        holdings_codes = list(holdings_dict.keys()) if isinstance(holdings_dict, dict) else []
        all_monitored = set(holdings_codes + watchlist)
        
        # 构建代码映射表
        code_mapping = {}
        for code in all_monitored:
            code_mapping[code] = code
            if '.' in code:
                code_mapping[code.split('.')[0]] = code
        
        # 非交易日：只检查不推送
        if not trade_day:
            return True, {
                'pushed_count': 0,
                'reason': 'non_trade_day',
                'checked_count': len(recent_news)
            }
        
        # 为每个目标分别筛选新闻
        all_targets = get_push_targets(impact_score=100, has_stock_match=False)  # 获取所有目标（传入高分以获取所有目标）
        
        if not all_targets:
            return True, {'pushed_count': 0, 'reason': 'no_push_targets'}
        
        # 准备新闻数据（预计算股票相关性）
        news_candidates = []
        for news in recent_news:
            if news.get('is_pushed') == 1:
                continue
            
            impact_score = news.get('impact_score', 0) or 0
            
            # 检查是否高影响股价
            title = news.get('title', '')
            content = news.get('content', '')
            is_high_impact = is_high_impact_news(title, content)
            if not is_high_impact:
                continue
            
            # 检查是否涉及持仓/监控股（显式关联）
            related_codes = []
            codes_str = news.get('related_stocks', '')
            if codes_str:
                related_codes = [c.strip() for c in codes_str.split(',') if c.strip()]
            
            is_in_pool = any(
                code in code_mapping or code in all_monitored
                for code in related_codes
            )
            
            # 检查是否涉及股票/板块机会（关键词匹配，用于发现池外机会）
            is_stock_related = is_in_pool or is_stock_related_news(title, content)
            
            news_candidates.append({
                'news': news,
                'impact_score': impact_score,
                'is_stock_related': is_stock_related,
                'is_in_pool': is_in_pool  # 是否在股票池内
            })
        
        # 按目标分别推送
        total_pushed_ids = set()
        total_pushed_count = 0
        
        for target in all_targets:
            # 为该目标筛选新闻
            target_news = []
            for item in news_candidates:
                impact = item['impact_score']
                stock_related = item['is_stock_related']
                
                # 检查影响力门槛
                if impact < target.min_impact:
                    continue
                
                # 检查是否只推送股票相关
                if target.stock_only and not stock_related:
                    continue
                
                target_news.append(item['news'])
            
            if not target_news:
                logger.info(f"目标 {target.name}: 无符合条件的新闻")
                continue
            
            # 取前3条
            to_push = target_news[:3]
            
            # 准备推送数据
            news_items = []
            news_ids = []
            
            for news in to_push:
                pub_time = news.get('publish_time', '')
                time_str = pub_time[11:16] if pub_time and len(pub_time) > 16 else '--:--'
                
                codes_str = news.get('related_stocks', '')
                stocks = [c.strip() for c in codes_str.split(',') if c.strip()] if codes_str else []
                
                content = news.get('content', '')
                summary = content[:80] + '...' if len(content) > 80 else content
                
                news_items.append({
                    'title': news.get('title', ''),
                    'summary': summary,
                    'time': time_str,
                    'impact_score': news.get('impact_score', 0),
                    'related_stocks': stocks
                })
                news_ids.append(news['id'])
            
            # 推送到该目标 - 统一使用卡片格式
            try:
                push_success = send_card_batch(
                    title=f"财联社 快讯 ({len(news_items)}条)",
                    news_list=news_items,
                    source="财联社",
                    group="caizhaojinbao"
                )
                
                if push_success:
                    logger.info(f"成功推送 {len(news_items)} 条到 {target.name}")
                    total_pushed_ids.update(news_ids)
                    total_pushed_count += len(news_items)
                else:
                    logger.error(f"推送到 {target.name} 失败")
                    
            except Exception as e:
                logger.error(f"推送到 {target.name} 异常: {e}")
        
        # 检测板块热点（用于选股结合）
        hotspot_msg = None
        if news_candidates:
            hotspots = detect_sector_hotspot([item['news'] for item in news_candidates])
            if hotspots:
                hotspot_msg = format_hotspot_alert(hotspots)
                logger.info(f"检测到 {len(hotspots)} 个板块热点")
        
        # 推送板块热点（使用卡片格式）
        if hotspot_msg and hotspots:
            try:
                # 构建板块热点卡片数据
                hotspot_cards = []
                for h in hotspots[:3]:
                    level = "🔴" if h.news_count >= 5 else "🟠" if h.news_count >= 3 else "📢"
                    # 处理时间格式
                    time_str = '--:--'
                    if hasattr(h, 'latest_news_time') and h.latest_news_time:
                        if isinstance(h.latest_news_time, str) and len(h.latest_news_time) >= 16:
                            time_str = h.latest_news_time[11:16]  # 从字符串提取 HH:MM
                    
                    hotspot_cards.append({
                        'title': f"{level} {h.name}",
                        'summary': f"相关新闻: {h.news_count}条 | 关键词: {', '.join(h.keywords[:3])}",
                        'time': time_str,
                        'impact_score': int(h.avg_impact),
                        'related_stocks': []
                    })
                
                send_card_batch(
                    title=f"板块热点预警 ({len(hotspots)}个板块)",
                    news_list=hotspot_cards,
                    source="热点监控",
                    show_impact_score=True,
                    show_related_stocks=False,
                    group="caizhaojinbao"
                )
                logger.info("板块热点预警已推送")
            except Exception as e:
                logger.error(f"板块热点推送失败: {e}")
        
        # 标记已推送（无论成功失败都标记）
        if total_pushed_ids:
            with get_conn() as conn:
                for news_id in total_pushed_ids:
                    conn.execute(
                        "UPDATE news_records SET is_pushed = 1 WHERE id = ?",
                        (news_id,)
                    )
                conn.commit()
        
        return True, {
            'pushed_count': total_pushed_count,
            'unique_news': len(total_pushed_ids),
            'targets': len(all_targets),
            'hotspots': len(hotspots) if hotspots else 0
        }
        
    except Exception as e:
        logger.error(f"新闻推送失败: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return False, {'error': str(e)}


def run_scheduler_loop():
    """
    运行调度器主循环
    
    每15分钟执行一次推送检查
    """
    import time
    
    logger.info("新闻推送调度器启动，间隔15分钟")
    
    while True:
        try:
            success, result = check_and_push_news()
            logger.info(f"推送结果: success={success}, {result}")
        except Exception as e:
            logger.error(f"调度器异常: {e}")
        
        # 等待15分钟
        time.sleep(15 * 60)


def run_once():
    """执行一次推送检查（用于测试）"""
    success, result = check_and_push_news()
    print(f"结果: success={success}")
    print(f"详情: {result}")
    return success, result


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1 and sys.argv[1] == "once":
        # 测试模式：执行一次
        run_once()
    else:
        # 守护模式：持续运行
        run_scheduler_loop()
