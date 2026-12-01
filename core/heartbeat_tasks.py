#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
心跳任务定义

使用 HeartbeatManager 统一管理
所有任务注册在这里，不再分散在各模块
"""

import sys
sys.path.insert(0, '.')

import logging
from datetime import datetime
from typing import Tuple, Any

from core.heartbeat_manager import register_task, run_all_tasks, get_task_history, get_heartbeat_manager
from core.database import get_current_holdings, get_watchlist_codes
# 2026-06-07 cleanup: removed unused imports check_and_notify, NewsDrivenAnalyzer (P0-4)

# ── 启动体检（网关启动5分钟后触发一次）──
HEALTHCHECK_DONE = False

def task_startup_healthcheck():
    """网关启动后首次心跳自动体检"""
    global HEALTHCHECK_DONE
    if HEALTHCHECK_DONE:
        return True, "跳过：已完成"
    try:
        from core.daily_healthcheck import run
        run()
        HEALTHCHECK_DONE = True
        return True, "全面体检已完成并推群"
    except Exception as e:
        return False, str(e)

# 注册为最高优先级启动任务
register_task("startup_healthcheck", task_startup_healthcheck, interval_minutes=0, priority=0)

logger = logging.getLogger("heartbeat.tasks")


# ═══════════════════════════════════════════════════════════
# 任务定义
# ═══════════════════════════════════════════════════════════

def task_cost_report() -> Tuple[bool, Any]:
    """
    费用报告任务
    每小时生成一次API调用费用报告
    收盘后(15:30)发送完整日报
    """
    try:
        from core.api_usage_tracker import (
            generate_daily_report, 
            check_budget_alert,
            get_daily_cost_summary
        )
        from core.feishu_bot import send_text_message
        from datetime import datetime
        
        now = datetime.now()
        hour = now.hour
        minute = now.minute
        
        # 获取今日费用汇总
        summary = get_daily_cost_summary()
        
        # 检查是否需要发送报告
        is_closing_time = (hour == 15 and minute >= 30) or (hour == 16 and minute <= 0)
        is_hourly = minute < 5  # 每小时的开始
        
        messages = []
        
        # 检查预算告警
        alert = check_budget_alert()
        if alert:
            messages.append(alert)
        
        # 收盘后发送完整报告
        if is_closing_time:
            report = generate_daily_report()
            messages.append(report)
        # 每小时发送简要汇总
        elif is_hourly and summary['total_calls'] > 0:
            brief = (
                f"📊 API费用小时报 ({now.strftime('%H:%M')})\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"今日总调用: {summary['total_calls']} 次\n"
                f"今日总费用: ¥{summary['total_money']:.2f}\n"
                f"Tushare: {summary['tushare_calls']}次 ({summary['tushare_points']}积分)\n"
                f"大模型: {summary['llm_calls']}次\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
            messages.append(brief)
        
        # 发送消息到招财进宝群
        for msg in messages:
            send_text_message(msg, group='caizhaojinbao')
        
        return True, {
            'checked': True,
            'is_closing': is_closing_time,
            'total_calls': summary['total_calls'],
            'total_money': summary['total_money']
        }
        
    except Exception as e:
        logger.error(f"费用报告任务失败: {e}")
        return False, str(e)


def task_news_crawl() -> Tuple[bool, Any]:
    """
    新闻采集任务
    每30分钟执行一次，采集最近新闻
    
    使用统一REST API入口，禁止单独调用爬虫
    带失败补偿机制：自动发现并补偿之前失败的区间
    """
    try:
        from services.news.realtime_news_api_with_recovery import get_news_api_with_recovery
        from core.news_storage import store_news_batch
        from core.trade_calendar import is_trade_day
        
        # 检查是否为交易日（但非交易日也采集，只是不推送）
        trade_day = bool(is_trade_day())
        
        # 使用带补偿的API
        api = get_news_api_with_recovery()
        
        # 采集新闻（自动补偿失败区间）
        news_items = api.fetch_with_recovery()
        
        if not news_items:
            return True, {'count': 0, 'source': 'realtime-news-api'}
        
        # 存储到数据库
        result = store_news_batch(news_items)
        stored_count = result.get('saved', 0)
        
        # 标记有新数据待分析（用于事件驱动分析）
        if stored_count > 0:
            from core.database import set_system_flag
            set_system_flag('new_news_available', '1')
            set_system_flag('last_news_crawl_time', datetime.now().isoformat())
            
            # 自动执行板块影响分析
            try:
                from core.news_sector_bridge import run_news_sector_analysis
                sector_result = run_news_sector_analysis()
                logger.info(f"板块分析: {sector_result.get('message', '')}")
            except Exception as se:
                logger.warning(f"板块分析跳过: {se}")
        
        return True, {
            'count': stored_count,
            'source': 'realtime-news-api',
            'trade_day': trade_day,
            'new_data_flag': stored_count > 0
        }
        
    except Exception as e:
        logger.error(f"新闻采集任务失败: {e}")
        return False, str(e)


def task_market_monitor() -> Tuple[bool, Any]:
    """
    市场监控任务
    每15分钟检查大盘和持仓，推送异动预警到招财进宝群
    """
    try:
        from core.realtime_api import get_price_now
        from core.feishu_bot import send_text_message, send_card_message
        from core.database import record_intraday_alert
        from core.heartbeat_formatter import (
            classify_alert, build_alert_dict,
            format_market_summary, format_market_alert_card,
        )
        
        # 获取监控股票池
        watchlist = get_watchlist_codes()
        holdings = get_current_holdings()
        
        # 合并持仓和监控股
        all_stocks = set(watchlist)
        if isinstance(holdings, dict):
            all_stocks.update(holdings.keys())
        
        # 股票名称映射（从DB watchlist获取名称，替代硬编码）
        stock_names = {}
        try:
            from core.business_store import active_watchlist_pairs
            stock_names = dict(active_watchlist_pairs())
        except Exception:
            pass
        
        alerts = []
        for code in all_stocks:
            try:
                pure_code = code.split('.')[0] if '.' in code else code
                data = get_price_now(pure_code)
                if data is None:
                    continue
                    
                close = data['price']
                pct = data['change']
                
                if data.get('pre_close', 0) == 0:
                    continue
                    
                should_alert, alert_pct = record_intraday_alert(code, close, pct)
                
                if should_alert:
                    name = stock_names.get(code, code.replace('.SH', '').replace('.SZ', ''))
                    alerts.append(build_alert_dict(code, name, close, pct, alert_pct))
                    
            except Exception as e:
                logger.error(f"监控 {code} 失败: {e}")
                continue
        
        # 推送预警（使用格式化器）
        if alerts:
            for alert in alerts:
                if abs(alert['pct']) >= 2 or abs(alert['alert_pct']) >= 2:
                    card = format_market_alert_card(alert)
                    if card:
                        send_card_message(card, group='caizhaojinbao')
                        logger.info(f"推送预警: {alert['name']} {alert['pct']:+.2f}%")
            
            summary = format_market_summary(alerts)
            if summary:
                # 附加板块热度信息
                try:
                    from core.domain.sector_tracker import get_sector_heat_ranking
                    ranking = get_sector_heat_ranking()
                    hot = [r for r in ranking if r['heat_score'] >= 40][:2]
                    if hot:
                        hot_str = ' | '.join(f"{h['sector_name']}{h['phase']}" for h in hot)
                        summary += f"\n\n🔥 板块: {hot_str}"
                except Exception:
                    pass
                send_text_message(summary, group='caizhaojinbao')
                logger.info(f"推送盘中快讯汇总")
        
        return True, {
            'checked_count': len(all_stocks),
            'alert_count': len(alerts),
            'timestamp': datetime.now().isoformat()
        }
        
    except Exception as e:
        logger.error(f"Market monitor failed: {e}")
        return False, str(e)


def task_daily_cleanup() -> Tuple[bool, Any]:
    """
    每日清理任务
    每天收盘后执行
    """
    try:
        # 清理过期缓存
        # 归档历史数据
        # 生成日报
        
        return True, {'cleaned': True}
        
    except Exception as e:
        logger.error(f"Daily cleanup failed: {e}")
        return False, str(e)


def task_emotion_analysis() -> Tuple[bool, Any]:
    """
    情绪分析任务
    每15分钟分析未处理新闻的情绪
    并更新市场情绪汇总
    """
    try:
        from core.emotion_integrator import get_emotion_integrator
        from core.database import get_conn
        
        integrator = get_emotion_integrator()
        
        with get_conn() as conn:
            cursor = conn.cursor()
            
            # 1. 获取未分析情绪的新闻
            cursor.execute("""
                SELECT nf.id, nf.title, nf.content, nf.related_stocks
                FROM news_feed nf
                LEFT JOIN news_emotion ne ON nf.id = ne.news_id
                WHERE ne.id IS NULL
                LIMIT 50
            """)
        
            news_list = cursor.fetchall()
            analyzed_count = 0
            
            for news_id, title, content, related_stocks in news_list:
                # 分析新闻情绪
                symbol = None
                if related_stocks:
                    # 提取第一个股票代码
                    symbol = related_stocks.split(',')[0] if ',' in related_stocks else related_stocks
                
                result = integrator.analyze_news_and_store(news_id, title, content or '', symbol)
                if result:
                    analyzed_count += 1
            
            # 2. 更新市场情绪汇总并记录历史
            emotion_summary = integrator.get_market_emotion_summary()
            
            cursor.execute("""
                INSERT INTO market_emotion_history (
                    market_emotion, emotion_label, emotion_trend,
                    sentiment_distribution, extreme_signal, news_count
                ) VALUES (?, ?, ?, ?, ?, ?)
            """, (
                emotion_summary.get('market_emotion'),
                emotion_summary.get('emotion_label'),
                emotion_summary.get('emotion_trend'),
                str(emotion_summary.get('sentiment_distribution')),
                emotion_summary.get('extreme_signal'),
                emotion_summary.get('news_count')
            ))
            
            conn.commit()
            
            logger.info(f"情绪分析完成: 分析了 {analyzed_count} 条新闻, "
                       f"当前市场情绪: {emotion_summary.get('emotion_label')}"
                       f"({emotion_summary.get('market_emotion')})")
            
            return True, {
                'analyzed_count': analyzed_count,
                'market_emotion': emotion_summary.get('market_emotion'),
                'emotion_label': emotion_summary.get('emotion_label'),
                'extreme_signal': emotion_summary.get('extreme_signal')
            }
        
    except Exception as e:
        logger.error(f"情绪分析任务失败: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return False, str(e)


def task_news_analysis_push() -> Tuple[bool, Any]:
    """
    新闻分析推送任务（智能分析路由 + 事件驱动）
    
    触发条件：
    1. 有新数据标记（采集任务设置）
    2. 或距离上次采集不超过5分钟（兜底）
    
    分析逻辑：
    1. 智能分类新闻类型（地缘/政策/业绩/行业/宏观/公司/市场）
    2. 根据类型选择最佳分析策略：
       - 地缘冲突 → 48小时时间线分析
       - 政策发布 → 政策影响评估+受益板块
       - 业绩公告 → 业绩超预期判断
       - 行业动态 → 板块联动分析
       - 公司公告 → 个股事件影响
       - 宏观数据 → 市场影响评估
       - 市场动态 → 资金流向/情绪分析
    3. 智能判断是否推送（基于类型+影响分+置信度）
    4. 按优先级排序推送
    """
    try:
        from services.news.smart_analyzer import SmartNewsAnalyzer, NewsType
        from core.database import get_conn, get_system_flag, set_system_flag
        from core.feishu_bot import send_text_message
        
        # 检查是否有新数据（事件驱动）
        has_new_data = get_system_flag('new_news_available') == '1'
        
        # 检查距离上次采集时间（兜底，防止标记丢失）
        last_crawl = get_system_flag('last_news_crawl_time')
        should_run = has_new_data
        
        if not has_new_data and last_crawl:
            try:
                last_time = datetime.fromisoformat(last_crawl)
                minutes_since = (datetime.now() - last_time).total_seconds() / 60
                if minutes_since <= 5:
                    should_run = True
            except:
                pass
        
        if not should_run:
            return True, {'checked': 0, 'pushed': 0, 'skipped': True, 'reason': 'no_new_data'}
        
        # 初始化智能分析器
        smart_analyzer = SmartNewsAnalyzer()
        
        # 获取未推送的新闻（≥40分，智能分析会进一步筛选）
        with get_conn() as conn:
            cursor = conn.execute("""
                SELECT id, title, content, source, publish_time, impact_score
                FROM news_records
                WHERE is_pushed = 0
                  AND impact_score >= 40
                ORDER BY impact_score DESC, publish_time DESC
                LIMIT 20
            """)
            
            news_list = cursor.fetchall()
        
        if not news_list:
            set_system_flag('new_news_available', '0')
            return True, {'checked': 0, 'pushed': 0, 'skipped': True, 'reason': 'no_news'}
        
        # 智能分析所有新闻
        analysis_results = []
        for news in news_list:
            result = smart_analyzer.analyze({
                'id': news['id'],
                'title': news['title'],
                'content': news['content'],
                'impact_score': news['impact_score']
            })
            result['news_id'] = news['id']
            result['news_title'] = news['title']
            analysis_results.append(result)
        
        # 筛选需要推送的（按优先级排序）
        pushable = [r for r in analysis_results if r['action_required']]
        pushable.sort(key=lambda x: x['priority'], reverse=True)
        
        # 限制每次最多推送5条，避免刷屏
        pushable = pushable[:5]
        
        pushed_count = 0
        pushed_ids = []
        type_stats = {}
        
        for result in pushable:
            news_id = result['news_id']
            classification = result['classification']
            news_type = classification.news_type.value
            
            # 统计类型
            type_stats[news_type] = type_stats.get(news_type, 0) + 1
            
            # 生成推送消息
            report = result['analysis_result']
            if report:
                # 可信度信息
                credibility = result.get('credibility', 1.0)
                cred_warnings = result.get('credibility_warnings', [])
                cred_emoji = "✅" if credibility >= 0.8 else "⚠️" if credibility >= 0.5 else "❌"
                
                # 添加新闻来源信息
                full_message = f"📰 {result['news_title'][:50]}...\n" + \
                             f"【类型】{news_type} | 【策略】{result['strategy']} | {cred_emoji}可信度{credibility:.0%}\n" + \
                             "-" * 35 + "\n" + report
                
                # 如果有可信度警告，添加到消息中
                if cred_warnings and credibility < 0.8:
                    full_message += "\n" + "-" * 35 + "\n⚠️ 注意: " + "; ".join(cred_warnings[:2])
                
                send_text_message(full_message, group='caizhaojinbao')
                pushed_count += 1
                pushed_ids.append(news_id)
                logger.info(f"推送[{news_type}]: {result['news_title'][:30]}... (策略:{result['strategy']})")
        
        # 标记所有已处理的新闻（包括未推送的）
        all_ids = [n['id'] for n in news_list]
        with get_conn() as conn:
            for nid in all_ids:
                conn.execute(
                    "UPDATE news_records SET is_pushed = 1, push_time = ? WHERE id = ?",
                    (datetime.now().isoformat(), nid)
                )
            conn.commit()
        
        # 清除新数据标记（分析完成）
        set_system_flag('new_news_available', '0')
        
        return True, {
            'checked': len(news_list),
            'analyzed': len(analysis_results),
            'pushed': pushed_count,
            'pushed_ids': pushed_ids,
            'type_stats': type_stats,
            'strategies_used': list(set(r['strategy'] for r in pushable))
        }
        
    except Exception as e:
        logger.error(f"News analysis push failed: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return False, str(e)


# ═══════════════════════════════════════════════════════════
# 任务注册
# ═══════════════════════════════════════════════════════════

def task_premarket_report() -> Tuple[bool, Any]:
    """
    盘前报告任务
    每天 8:00-8:30 自动生成盘前简报并推送到招财进宝群
    
    包含：
    1. 全球宏观行情（美股/亚股/商品/外汇）
    2. 昨晚至今重大新闻（影响力>=60）
    3. 盘前推断（基于新闻的预测）
    4. 监控股票池关注点
    
    推断记录保存到数据库，收盘后验证
    """
    try:
        from datetime import datetime, timedelta
        from core.feishu_bot import send_text_message
        from core.database import get_conn
        import requests
        import json
        
        now = datetime.now()
        hour, minute = now.hour, now.minute
        
        # 只在 8:00-8:30 执行盘前报告
        if not (hour == 8 and 0 <= minute <= 30):
            return True, {'skipped': True, 'reason': '不在盘前报告时段'}
        
        # 检查今天是否已经生成过盘前报告
        today = now.strftime('%Y-%m-%d')
        with get_conn() as conn:
            cursor = conn.execute(
                'SELECT COUNT(*) as cnt FROM premarket_reports WHERE date = ?',
                (today,)
            )
            if cursor.fetchone()['cnt'] > 0:
                return True, {'skipped': True, 'reason': '今日盘前报告已生成'}
        
        # RealtimeNews API配置
        API_KEY = ''
        
        # 1. 获取全球宏观行情
        macro_data = {}
        try:
            url = 'https://realtime-news.top/api/quant/macro'
            resp = requests.get(url, params={'api_key': API_KEY}, timeout=10)
            macro_data = resp.json()
        except Exception as e:
            logger.error(f"获取宏观行情失败: {e}")
        
        # 2. 获取昨晚至今新闻（14小时窗口）
        news_list = []
        try:
            start_time = (now - timedelta(hours=14)).strftime('%Y-%m-%d %H:%M:%S')
            url = 'https://realtime-news.top/api/quant/news'
            params = {'api_key': API_KEY, 'start_date': start_time, 'limit': 100}
            resp = requests.get(url, params=params, timeout=10)
            news_list = resp.json() if isinstance(resp.json(), list) else []
        except Exception as e:
            logger.error(f"获取新闻失败: {e}")
        
        # 筛选高影响力新闻
        important_news = [n for n in news_list if n.get('impact_score', 0) >= 60]
        important_news.sort(key=lambda x: x.get('impact_score', 0), reverse=True)
        
        # 3. 生成盘前推断（使用推理规则引擎）
        from core.premarket_inference import generate_inferences
        unique_inferences = generate_inferences(important_news[:10])
        
        # 4. 构建盘前简报消息
        lines = []
        lines.append(f"📅 {today} 盘前简报")
        lines.append("━━━━━━━━━━━━━━━━━━━━━")
        
        # 宏观行情
        lines.append("\n🌍 全球宏观行情")
        if macro_data and 'error' not in macro_data:
            a_share = macro_data.get('a_share', {})
            hk = macro_data.get('hk', {})
            us = macro_data.get('us', {})
            commodity = macro_data.get('commodity', {})
            
            lines.append(f"  A股: 上证 {a_share.get('close', 0):.2f} ({a_share.get('change_pct', 0):+.2f}%)")
            lines.append(f"  港股: 恒生 {hk.get('close', 0):.2f} ({hk.get('change_pct', 0):+.2f}%)")
            lines.append(f"  美股: 道指 {us.get('dow', 0):.2f} ({us.get('dow_change_pct', 0):+.2f}%)")
            lines.append(f"  商品: 原油 ${commodity.get('oil', 0):.2f} ({commodity.get('oil_change_pct', 0):+.2f}%)")
        else:
            lines.append("  宏观行情获取失败")
        
        # 重大新闻
        lines.append("\n📰 昨晚至今重大新闻")
        if important_news:
            for news in important_news[:5]:
                source = news.get('source', '未知')
                title = news.get('title', '')[:30]
                impact = news.get('impact_score', 0)
                lines.append(f"  • [{source}] {title}... ({impact}分)")
        else:
            lines.append("  无重大新闻")
        
        # 板块热度
        # 板块精选
        lines.append("\n🔥 板块精选")
        try:
            from core.domain.sector_selector import select_sector_picks
            picks_result = select_sector_picks(min_heat_score=30, top_n=2)
            
            if picks_result['hot_sectors']:
                for h in picks_result['hot_sectors'][:3]:
                    lines.append(f"  {h['sector_name']}: {h['phase']} (热度{h['heat_score']})")
            
            if picks_result['picks']:
                lines.append("")
                seen = set()
                for p in picks_result['picks']:
                    if p['code'] in seen:
                        continue
                    seen.add(p['code'])
                    score = p.get('composite_score', 0)
                    reasons = ' | '.join(p.get('reasons', [])[:2])
                    lines.append(f"  [{p['sector']}] {p.get('name', p['code'])} ({score}分) {reasons}")
                lines.append(f"\n  → 今日关注: {picks_result['summary']}")
            else:
                lines.append("  暂无精选标的")
        except Exception:
            lines.append("  板块数据获取失败")
        
        # 推断汇总
        if unique_inferences:
            lines.append("\n💡 盘前推断")
            for inf in unique_inferences[:3]:
                lines.append(f"  {inf['stock']}: {inf['prediction']} [{inf['confidence']}置信度]")
        
        message = "\n".join(lines)
        
        # 附加费用信息
        try:
            from core.cost_tracker import get_cost_text
            cost_info = get_cost_text()
            message += f"\n\n[Cost] {cost_info}"
        except:
            pass
        
        from core.feishu_bot import send_text_message
        send_text_message(message, group='caizhaojinbao')
        
        return True, {'message': message, 'date': today, 'news_count': len(important_news), 'inferences': len(unique_inferences)}
        
    except Exception as e:
        logger.error(f"Premarket briefing failed: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return False, str(e)




def task_stock_picking() -> Tuple[bool, Any]:
    """
    智能选股任务
    收盘后执行 (15:30-16:00)，运行10策略选股
    """
    try:
        from core.stock_picker import run_stock_picking, format_picks_for_display
        from core.database import get_conn
        from datetime import datetime
        
        now = datetime.now()
        hour, minute = now.hour, now.minute
        
        # 只在 15:30-16:00 执行选股
        if not (hour == 15 and minute >= 30) and not (hour == 16 and minute <= 0):
            return True, {'skipped': True, 'reason': '不在选股时段'}
        
        # 检查今天是否已经选过股
        today = now.strftime('%Y-%m-%d')
        with get_conn() as conn:
            cursor = conn.execute(
                'SELECT COUNT(*) as cnt FROM stock_picks WHERE date = ?',
                (today,)
            )
            if cursor.fetchone()['cnt'] > 0:
                return True, {'skipped': True, 'reason': '今日已选股'}
        
        # 执行选股
        results = run_stock_picking()
        
        # 统计结果
        total_picks = sum(len(stocks) for stocks in results.values())
        
        return True, {
            'executed': True,
            'strategies': len(results),
            'total_picks': total_picks
        }
        
    except Exception as e:
        logger.error(f"选股任务失败: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return False, str(e)


def task_api_health_monitor() -> Tuple[bool, Any]:
    """
    API健康监控任务
    每次心跳检查所有API接口健康状态
    发现异常立即推送预警
    """
    try:
        from core.api_monitor import check_api_health, send_api_alert
        
        # 检查健康状态
        alerts = check_api_health()
        
        if alerts:
            # 发送预警
            send_api_alert(alerts)
            return True, {
                'checked': True,
                'alerts': len(alerts),
                'alerted': True,
                'apis': [a['api_name'] for a in alerts]
            }
        else:
            return True, {
                'checked': True,
                'alerts': 0,
                'alerted': False
            }
            
    except Exception as e:
        logger.error(f"API健康监控任务失败: {e}")
        return False, str(e)


def register_all_tasks():
    """注册所有心跳任务"""
    
    # 新闻推送已分离到独立定时任务，见 services/news/news_scheduler.py
    # 心跳系统不再负责新闻推送
    
    # API健康监控 - 最高优先级，每次心跳都检查
    register_task(
        name="api_health_monitor",
        handler=task_api_health_monitor,
        interval_minutes=1,  # 每次心跳都检查
        priority=5  # 最高优先级
    )
    
    # 新闻采集 - 每30分钟增量获取一次（主人要求）
    # 每次最多500条，使用上次最后一条时间作为下次开始时间
    register_task(
        name="news_crawl",
        handler=task_news_crawl,
        interval_minutes=30,  # 30分钟间隔
        priority=15
    )
    
    # 市场监控 - 中优先级，每15分钟
    # [已禁用] 有重复输出bug，待修复
    # register_task(
    #     name="market_monitor", 
    #     handler=task_market_monitor,
    #     interval_minutes=15,
    #     priority=20
    # )
    
    # 每日清理 - 低优先级，每天一次（通过时间判断）
    register_task(
        name="daily_cleanup",
        handler=task_daily_cleanup,
        interval_minutes=60,  # 每小时检查一次是否需要执行
        priority=100
    )
    
    # 新闻分析推送 - 每5分钟检查并推送板块分析
    # 修复：美伊和谈新闻没有关联到石油板块的问题
    register_task(
        name="news_analysis_push",
        handler=task_news_analysis_push,
        interval_minutes=5,
        priority=10  # 高优先级，确保及时处理
    )
    
    # 情绪分析任务 - 每15分钟分析新闻情绪并更新市场情绪
    register_task(
        name="emotion_analysis",
        handler=task_emotion_analysis,
        interval_minutes=15,
        priority=12  # 在新闻推送之后执行
    )
    
    # 盘前报告任务 - 每天 8:55-9:10 执行
    register_task(
        name="premarket_report",
        handler=task_premarket_report,
        interval_minutes=5,  # 每5分钟检查一次是否在时段内
        priority=8  # 高优先级，盘前必须执行
    )
    
    # 智能选股任务 - 收盘后执行 (15:30-16:00)
    register_task(
        name="stock_picking",
        handler=task_stock_picking,
        interval_minutes=60,  # 每小时检查一次是否在选股时段
        priority=25
    )
    
    logger.info("All heartbeat tasks registered")


# ═══════════════════════════════════════════════════════════
# 主入口
# ═══════════════════════════════════════════════════════════

def run_heartbeat(force: bool = False) -> dict:
    """
    执行心跳
    
    这是主入口，每次收到心跳消息时调用
    
    Args:
        force: 是否强制执行所有任务（忽略间隔）
        
    Returns:
        执行结果汇总
    """
    # 确保任务已注册
    register_all_tasks()
    
    # 执行所有到期任务
    results = run_all_tasks(force=force)
    
    # 检查是否有新闻需要推送
    news_result = results.get('news_check', {})
    if news_result.get('success') and news_result.get('result', {}).get('pushed_count', 0) > 0:
        # 有新闻，返回消息内容
        messages = news_result['result'].get('messages', [])
        return {
            'has_news': True,
            'messages': messages,
            'all_results': results
        }
    
    return {
        'has_news': False,
        'all_results': results
    }


def get_status() -> dict:
    """获取心跳系统状态"""
    from core.heartbeat_manager import get_heartbeat_manager
    
    manager = get_heartbeat_manager()
    
    return {
        'tasks': manager.get_task_status(),
        'recent_history': manager.get_history(limit=10)
    }


if __name__ == '__main__':
    # 测试运行
    print("Testing heartbeat...")
    result = run_heartbeat(force=True)
    print("\nResult:", result)
    
    print("\nStatus:")
    print(get_status())


# ═══════════════════════════════════════════
# 自动注册定时任务（不依赖"我记得"）
# ═══════════════════════════════════════════

# ── 工具函数 ──
def _is_trading_time():
    """交易时段门控: 交易日 08:55-15:30, 午休11:30-13:00静默"""
    from datetime import datetime
    from core.trading_calendar import is_trade_day
    if not is_trade_day():
        return False
    now = datetime.now()
    h, m = now.hour, now.minute
    if h == 8 and m >= 55: return True
    if 9 <= h < 11 or (h == 11 and m <= 30): return True
    if 13 <= h < 15: return True
    if h == 15 and m <= 30: return True
    return False

def _safe_run(fn, name='task'):
    """异常保护包装: 单个任务崩溃不影响其他"""
    try:
        return fn()
    except Exception as e:
        import logging
        logging.getLogger('heartbeat').error(f'{name} failed: {e}')
        return False, str(e)

# ── 止损冷却缓存 ──
_stop_cooldown = {}  # {code_type: last_push_time}

def _should_push_stop(code, alert_type):
    """止损告警冷却: 同股同类型60分钟内不重复"""
    import time
    key = f'{code}_{alert_type}'
    now = time.time()
    if key in _stop_cooldown and now - _stop_cooldown[key] < 3600:
        return False
    _stop_cooldown[key] = now
    return True


def _register_all_tasks():
    """Register all timed tasks"""
    manager = get_heartbeat_manager()
    from pathlib import Path
    DB_PATH = Path('./data/openclaw.db')
    
    # ── 每日体检（启动后首次心跳）──
    def task_daily_healthcheck():
        import os
        hc_file = './.hc_today'
        today = datetime.now().strftime('%Y-%m-%d')
        if os.path.exists(hc_file):
            with open(hc_file) as f:
                if f.read().strip() == today:
                    return True, 'skip'
        from core.daily_healthcheck import run as run_hc
        run_hc()
        with open(hc_file, 'w') as f:
            f.write(today)
        return True, 'OK'
    # DISABLED: daily_healthcheck (not affecting v5.2)
    
    # ── 每15分钟（仅交易时段）──
    def task_stop_loss():
        if not _is_trading_time():
            return True, 'skip: non-trading'
        from core.stop_loss_monitor import check_stop_loss, push_stop_alert
        # 2026-06-07: 本周只推你的持仓(tongxin)
        for a in check_stop_loss('tongxin'):
            if _should_push_stop(a['code'], a['type']):
                push_stop_alert(a)
        # 价格异动告警
        from core.p0_fixes import check_price_alerts, push_price_alerts
        push_price_alerts(check_price_alerts())
        return True, 'OK'
    manager.register('stop_loss', task_stop_loss, interval_minutes=15, priority=10)
    
    # ── 每小时（仅交易时段）──
    def task_multi_risk():
        if not _is_trading_time():
            return True, 'skip'
        return _safe_run(lambda: _do_multi_risk(), 'multi_risk')
    
    def _do_multi_risk():
        from core.stop_loss_monitor import check_multi_position_risk
        risks = check_multi_position_risk()
        if risks:
            from core.feishu_bot import send_text_message
            send_text_message('[multi_risk] '+'; '.join(risks))
        return True, 'OK'
    # DISABLED 2026-06-10: not needed for 2-stock portfolio
    # manager.register('multi_risk', task_multi_risk, interval_minutes=60, priority=20)
    
    # ── 大盘/板块预警（交易时段15分钟, 用rt_k实时价）──
    def task_market_alert():
        if not _is_trading_time():
            return True, 'skip'
        from core.feishu_bot import send_text_message
        from core.realtime_api import get_price_now
        alerts=[]
        # 大盘: 上证000001.SH 沪深300 000300.SH
        warns=[]
        for idx_code,idx_name in [('000001.SH','上证指数'),('000300.SH','沪深300')]:
            p=get_price_now(idx_code)
            if p and p.get('price') and p.get('pre_close'):
                chg=(p['price']-p['pre_close'])/p['pre_close']*100
                if chg<-1.5:
                    alerts.append(f'[严重] {idx_name}: {chg:+.1f}%')
                elif chg<-0.8:
                    warns.append(f'[注意] {idx_name}: {chg:+.1f}%')
        
        all_msgs=alerts+warns
        if all_msgs:
            send_text_message('[market_alert]\n'+'\n'.join(all_msgs))
        return True, f'{len(all_msgs)} alerts'
    manager.register('market_alert', task_market_alert, interval_minutes=15, priority=15)
    
    # ── 盘前状态(8:58-9:02推送一次) ──
    def task_premarket_status():
        h,m=datetime.now().hour,datetime.now().minute
        if not (h==8 and m>=58) and not (h==9 and m<=2):
            return True,'skip'
        from core.feishu_bot import send_text_message
        import sqlite3 as _s
        db=_s.connect(str(DB_PATH),timeout=5)
        # K线
        k=db.execute("SELECT COUNT(DISTINCT code) FROM cache_daily WHERE trade_date>='2026-05-20'").fetchone()[0]
        # L2
        d=datetime.now().strftime('%Y-%m-%d')
        from core.l2_pg import fetchone
        l2=fetchone("SELECT COUNT(*) FROM l2_trans WHERE trade_date=%s",(d,))[0]
        db.close()
        msg=f'[premarket_status] {datetime.now().strftime("%m-%d %H:%M")}\nK线覆盖: {k}只 | L2今日: {l2}条\n止损监控: 就绪 | 大盘预警: 就绪'
        send_text_message(msg)
        return True,'OK'
    manager.register('premarket_status', task_premarket_status, interval_minutes=5, priority=4)
    
    def task_breakout():
        if not _is_trading_time():
            return True, 'skip'
        return _safe_run(lambda: _do_breakout(), 'breakout')
    
    def _do_breakout():
        from core.p0_fixes import scan_and_feed_k26
        tasks = scan_and_feed_k26()
        return True, f'{len(tasks)} high-score tasks'
    # DISABLED: not needed for v5.2/risk
    # DISABLED: breakout (not affecting v5.2)
    
    # ── 每天开盘一次 ──
    def task_nudge():
        if datetime.now().hour != 9:
            return True, 'skip: not market open'
        return _safe_run(lambda: _do_nudge(), 'nudge')
    
    def _do_nudge():
        from core.memory_nudge import check_nudges, push_nudge
        for n in check_nudges():
            push_nudge(n)
        return True, 'OK'
    # DISABLED: not needed for v5.2/risk
    # DISABLED: nudge (not affecting v5.2)
    
    # ── 每天收盘 ──
    def task_evolution():
        if datetime.now().hour != 15:
            return True, 'skip'
        return _safe_run(lambda: _do_evolution(), 'evolution')
    
    def _do_evolution():
        from core.retro_learner import run_retro_analysis
        from core.self_evolution import evolution_cycle
        run_retro_analysis()
        evolution_cycle()
        return True, 'OK'
    # DISABLED: not needed for v5.2/risk
    # DISABLED: evolution (not affecting v5.2)
    
    # ── 盘后验证（15:30）──
    def task_accuracy():
        if datetime.now().hour != 15 or datetime.now().minute < 30:
            return True, 'skip'
        from core.accuracy_tracker import verify_today_accuracy
        result = verify_today_accuracy()
        return True, 'accuracy=%d%%' % result.get('accuracy', 0)
    # DISABLED: not needed for v5.2/risk
    # DISABLED: accuracy (not affecting v5.2)
    
    # ── L2校验（21:00）──
    def task_l2_validation():
        if datetime.now().hour != 21:
            return True, 'skip'
        from core.l2_validation import run_daily_l2_comparison
        result = run_daily_l2_comparison()
        return True, '%d/%d issues' % (result['issues'], result['total'])
    # DISABLED: not needed for v5.2/risk
    # DISABLED: l2_validation (not affecting v5.2)
    
    # ── L2覆盖检查（08:30+15:30）──
    def task_l2_coverage():
        h = datetime.now().hour; m = datetime.now().minute
        if (h == 8 and m >= 30) or h == 15:
            from core.l2_coverage_check import run_coverage_check
            result = run_coverage_check()
            return True, '%d gaps' % result.get('gaps', 0)
        return True, 'skip'
    # DISABLED: not needed for v5.2/risk
    # DISABLED: l2_coverage (not affecting v5.2)
    
    # ── 盘前简报（8:55, 新版含宏观+持仓+L2信号）──
    def task_premarket():
        if datetime.now().hour != 8 or datetime.now().minute > 55:
            return True, 'skip'
        from core.premarket_brief import run_premarket_brief
        run_premarket_brief()
        return True, 'OK'
    # DISABLED: not needed for v5.2/risk
    # DISABLED: premarket (not affecting v5.2)
    
    # ── L2数据确认（9:05, 确认MQTT已启动+数据在流）──
    def task_l2_morning():
        if datetime.now().hour != 9 or datetime.now().minute > 15:
            return True, 'skip'
        from core.l2_morning_check import check_l2_and_push
        status = check_l2_and_push()
        return True, status
    manager.register('l2_morning', task_l2_morning, interval_minutes=1440, priority=8)
    
    # ── L2汇总入库（15:30）──
    def task_l2_summary():
        if datetime.now().hour != 15 or datetime.now().minute < 30:
            return True, 'skip'
        from core.l2_summary import init_l2_summary, compute_and_store_l2_summary
        CODES = ['000762','002085','002261','002272','002896','002906','300170','600010','600118',
                 '600206','600536','600595','601899','603019','000938','002709','300339','600487']
        today = int(datetime.now().strftime('%Y%m%d'))
        init_l2_summary()
        stored = 0
        for code in CODES:
            try:
                compute_and_store_l2_summary(code, today)
                stored += 1
            except: pass
        return True, '%d/18 stored' % stored
    # DISABLED: l2_summary (not affecting v5.2)
    
    # ── L2中断检查（盘中每5分钟，无新数据>10分钟→告警）──
    _l2_last_count = 0
    def task_l2_interrupt():
        global _l2_last_count
        from datetime import datetime as dt
        if dt.now().hour < 9 or dt.now().hour >= 15:
            return True, 'skip'
        today = dt.now().strftime('%Y-%m-%d')
        import requests
        from core.l2_pg import fetchone
        cnt = fetchone("SELECT COUNT(*) FROM l2_trans WHERE trade_date=%s", (today,))[0]
        if _l2_last_count > 0 and cnt == _l2_last_count:
            from core.feishu_bot import send_text_message
            send_text_message(f'[l2_interrupt] L2数据中断告警! 5分钟内无新数据流入\n当前: {cnt}条')
            _l2_last_count = cnt
            return True, 'INTERRUPTED'
        _l2_last_count = cnt
        return True, f'{cnt}条'
    manager.register('l2_interrupt', task_l2_interrupt, interval_minutes=5, priority=12)
    
    # ── 新闻增量检查（每小时）──
    def task_news_gap():
        if datetime.now().minute > 10:
            return True, 'skip'
        from core.news_gap_check import check_news_gap, incremental_backfill
        r = check_news_gap()
        if r.get('gap'):
            result = incremental_backfill()
            return True, 'backfilled %d' % result.get('new', 0)
        return True, '%d OK' % r['count']
    # DISABLED: not needed for v5.2/risk
    # DISABLED: news_gap (not affecting v5.2)
    
    # ── L2一致性抽样（交易时段每小时）──
    def task_l2_sync():
        if datetime.now().hour < 9 or datetime.now().hour > 15:
            return True, 'skip'
        from core.l2_sync_check import run_consistency_check
        result = run_consistency_check()
        return True, 'OK=%d gaps=%d' % (result['verify_ok'], result['gaps'])
    # DISABLED: not needed for v5.2/risk
    # DISABLED: l2_sync (not affecting v5.2)
    
    # ── L2增量同步: 已迁移至Windows定时任务(每晚20:35),心跳不再执行 ──
    # 保留检查: 如果Windows任务没跑, 心跳检测到缺口会推告警
    def task_l2_sync_check():
        h = datetime.now().hour
        if h < 9 or h > 21:
            return True, 'skip'
        from core.l2_coverage_check import check_daily_coverage
        result = check_daily_coverage()
        return True, 'coverage=%d%%' % result.get('coverage', 100)
    # DISABLED: not needed for v5.2/risk
    # DISABLED: l2_sync_check (not affecting v5.2)
    
    # ── 盘前L2健康检查（08:30-09:00）──
    def task_l2_health():
        from datetime import datetime as dt, date
        now=dt.now()
        if now.hour<8 or now.hour>=9:return True,'skip'
        from core.l2_pg import fetchone
        td=date.today().isoformat()
        cnt,codes=fetchone('SELECT COUNT(*),COUNT(DISTINCT code) FROM l2_trans WHERE trade_date=%s',(td,))
        if cnt>1000 and codes>=20:
            return True,'OK:%d/%dstocks'%(cnt,codes)
        # 异常推送
        from services.news.news_collector_service import send_feishu_alert
        send_feishu_alert('L2异常:%d条/%d只'%(cnt,codes),title='L2健康检查')
        return True,'WARN:%d/%d'%(cnt,codes)
    # DISABLED: l2_health (not affecting v5.2)
    
    # ── Hermes数据同步（交易时段2分钟）──
    def task_hermes_sync():
        from datetime import datetime as dt
        if dt.now().hour<9 or dt.now().hour>=15:return True,'skip'
        from core.hermes_sync import sync_l2_snapshot,sync_all
        s=sync_l2_snapshot()
        if dt.now().minute%5==0:
            sync_all()
        return True,'L2:%d'%s
    # DISABLED: not needed for v5.2/risk
    # DISABLED: hermes_sync (not affecting v5.2)
    
    # ── 突破蓄力扫描（交易时段30分钟）──
    def task_breakout_scan():
        from datetime import datetime as dt
        if dt.now().hour<9 or dt.now().hour>=15:return True,'skip'
        from core.breakout_scanner import scan_breakout_setup
        from core.mqtt_config import get_default_stocks
        results=scan_breakout_setup(get_default_stocks())
        if results:
            top=results[0]
            return True,'%d signals, top=%s(%d)'%(len(results),top['code'],top['score'])
        return True,'no signals'
    # DISABLED: not needed for v5.2/risk
    # DISABLED: breakout_scan (not affecting v5.2)
    
    # ── 板块共振下跌预警（交易时段5分钟, 3只以上同板块跌>2%→告警）──
    def task_sector_panic():
        from datetime import datetime as dt
        if dt.now().hour < 9 or dt.now().hour >= 15:
            return True, 'skip'
        from core.sector_panic_alert import push_sector_alerts
        r = push_sector_alerts()
        if r['pushed']:
            return True, 'ALERT:%d sectors' % len(r.get('alerts', []))
        return True, 'ok'
    # DISABLED: not needed for v5.2/risk
    # DISABLED: sector_panic (not affecting v5.2)
    
    # ── 全市场情绪异常扫描（交易时段10分钟，匹配股票池）──
    def task_sentiment_scan():
        from datetime import datetime as dt
        if dt.now().hour < 9 or dt.now().hour >= 15:
            return True, 'skip'
        from core.market_sentiment_scan import check_and_alert
        r = check_and_alert()
        if r['pushed']:
            return True, 'SENT:%d alerts' % r.get('alerts', 0)
        return True, 'ok'
    # DISABLED: not needed for v5.2/risk
    # DISABLED: sentiment_scan (not affecting v5.2)
    
    # ── 收盘复盘（15:05,必须执行）──
    def task_daily_retro():
        from datetime import datetime as dt, date
        now=dt.now()
        # 15:00-15:30之间触发,且今天还没跑过
        if now.hour!=15 or now.minute>30:return True,'skip'
        # 检查今天是否已跑
        import sqlite3
        c=sqlite3.connect(str(DB_PATH))
        cur=c.cursor()
        cur.execute("SELECT value FROM heartbeat_state WHERE key='retro_%s'"%date.today().isoformat())
        if cur.fetchone():
            c.close()
            return True,'already_done'
        c.execute("INSERT OR REPLACE INTO heartbeat_state(key,value) VALUES('retro_%s','running')"%date.today().isoformat())
        c.commit();c.close()
        # 回退分析+自我进化
        from core.retro_learner import run_retro_analysis
        from core.self_evolution import evolution_cycle
        r=run_retro_analysis()
        evolution_cycle()
        return True,'retro:%d highs/%d lows'%(r.get('highs',0),r.get('lows',0))
    # DISABLED: not needed for v5.2/risk
    # DISABLED: daily_retro (not affecting v5.2)
    
    # ── 收盘复盘二轮(21:00,CH数据补全后)──
    def task_retro_night():
        from datetime import datetime as dt, date
        now=dt.now()
        if now.hour!=21 or now.minute>10:return True,'skip'
        import sqlite3
        c=sqlite3.connect(str(DB_PATH))
        cur=c.cursor()
        cur.execute("SELECT value FROM heartbeat_state WHERE key='retro_night_%s'"%date.today().isoformat())
        if cur.fetchone():
            c.close()
            return True,'already_done'
        c.execute("INSERT OR REPLACE INTO heartbeat_state(key,value) VALUES('retro_night_%s','running')"%date.today().isoformat())
        c.commit();c.close()
        # 先跑l2_summary确保数据完整
        from core.l2_summary import init_l2_summary,compute_and_store_l2_summary
        from core.mqtt_config import get_default_stocks
        init_l2_summary()
        today_int=int(date.today().strftime('%Y%m%d'))
        for s in get_default_stocks():
            try:compute_and_store_l2_summary(s,today_int)
            except:pass
        # 再跑复盘
        from core.retro_learner import run_retro_analysis
        r=run_retro_analysis()
        return True,'night_retro:%d highs/%d lows'%(r.get('highs',0),r.get('lows',0))
    # DISABLED: not needed for v5.2/risk
    # DISABLED: retro_night (not affecting v5.2)
    
    # ── 余额检查（08:00）──
    def task_balance():
        if datetime.now().hour != 8 or datetime.now().minute < 30:
            return True, 'skip'
        from core.balance_tracker import push_balance_report
        result = push_balance_report()
        return True, 'DS:%.0f(-%.0f) Kimi:%.0f(-%.0f)' % (result['ds'],result['ds_spent'],result['kimi'],result['kimi_spent'])
    manager.register('balance', task_balance, interval_minutes=1440, priority=1)
    
    # ── 情绪面推送（交易时段30分钟）──
    def task_sentiment_push():
        if not _is_trading_time():
            return True, 'skip'
        try:
            from core.sentiment_source import quick_sentiment_report, get_sector_heat
            from core.feishu_bot import send_text_message
            report = quick_sentiment_report()
            send_text_message(report)
            heat = get_sector_heat()
            if heat:
                hot_names = ', '.join(h.get('sector_name',h.get('sector','?')) for h in heat[:5])
                send_text_message(f'[板块热度] {hot_names}')
            return True, 'OK'
        except Exception as e:
            return False, str(e)
    manager.register('sentiment_push', task_sentiment_push, interval_minutes=10, priority=5)
    
    # ── 早盘新闻推送（8:30-8:35, 重点新闻逐条推+归纳）──
    def task_morning_news():
        try:
            from core.news_source import get_market_news
            from core.feishu_bot import send_text_message
            news = get_market_news(200)
            important = [n for n in news if n.get('is_important') in (1, '1', True)]
            for n in important:
                t = (n.get('time', '') or '')[:16]
                title = n.get('title', n.get('headline', ''))
                source = n.get('source', '')
                msg = f"[{t}] {title}"
                if source: msg += f" [{source}]"
                send_text_message(msg)
            # 归纳总结
            if important:
                summary = f"[新闻速览 {datetime.now().strftime('%m-%d %H:%M')}]\n{len(important)}条重点, 关键词: "
                kws = {}
                for n in important:
                    for kw in ['美股','芯片','AI','原油','黄金','通胀','央行','算力','新能源']:
                        if kw in n.get('title',''): kws[kw] = kws.get(kw,0) + 1
                top = sorted(kws.items(), key=lambda x:x[1], reverse=True)[:3]
                summary += ', '.join([f'{k}({v})' for k,v in top])
                send_text_message(summary)
            return True, f'{len(important)} pushed'
        except Exception as e:
            return False, str(e)
    # 已由news_daemon.py 24h接管
    # manager.register('morning_news', task_morning_news, interval_minutes=30, priority=3)
    
    # ---- 盘前预判 9:00推送 ----
    def task_opening_predict():
        if not _is_trading_time(): return True, 'skip'
        now = datetime.now()
        if now.hour != 9 or now.minute > 5: return True, 'skip'
        from core.opening_predictor import predict_opening_direction, format_prediction_message
        from core.feishu_bot import send_feishu_alert
        result = predict_opening_direction()
        msg = format_prediction_message(result)
        send_feishu_alert(msg, title='盘前预判')
        return True, result
    manager.register('opening_predict', task_opening_predict, interval_minutes=5, priority=1)
    
    # ---- 全市场股性扫描 定点快照
    def task_stock_scanner():
        if not _is_trading_time(): return True, 'skip'
        now = datetime.now()
        h, m = now.hour, now.minute
        # 六个定点快照: 9:30, 10:00, 13:02, 14:10, 14:30, 15:00+  (窗口+/-5分)
        is_snapshot = (
            (h == 9 and 25 <= m <= 35) or
            (h == 10 and m <= 10) or
            (h == 13 and m <= 7) or
            (h == 14 and 5 <= m <= 20) or
            (h == 14 and 25 <= m <= 35) or
            (h >= 15)
        )
        if not is_snapshot:
            return True, 'skip'
        try:
            from core.stock_scanner import scan
            top, new = scan()
            from core.feishu_bot import send_text_message
            if new:
                items = [f"{s['name']}({s['code']}){s['score']}分" for s in new[:8]]
                send_text_message(f"[股性扫描·建议入池]\n" + '\n'.join(items))
            return True, f'scanned {len(top)}/{len(new)}'
        except Exception as e:
            return False, str(e)
    manager.register('stock_scanner', task_stock_scanner, interval_minutes=10, priority=4)
    
    # ---- youzi风险裁判 9:26竞价 (盘中关键)
    def task_risk_scan():
        now = datetime.now()
        if not (now.hour == 9 and 25 <= now.minute <= 30):
            return True, 'skip'
        try:
            from youzi.risk_scan import run
            from core.feishu_bot import send_text_message
            result = run(morning=True)
            send_text_message(result)
            return True, 'pushed'
        except Exception as e:
            return False, str(e)
    manager.register('risk_scan', task_risk_scan, interval_minutes=5, priority=2)
    
    # ---- youzi三规则影子扫描(盘后)
    def task_three_rules():
        now = datetime.now()
        if now.hour < 15: return True, 'skip'
        try:
            import subprocess
            r = subprocess.run(['python', '-m', 'youzi.rules.three_rules', 'scan'],
                             capture_output=True, text=True, timeout=60, cwd='.')
            from core.feishu_bot import send_text_message
            if r.stdout.strip():
                send_text_message(r.stdout.strip()[:3000])
            return True, 'scanned'
        except Exception as e:
            return False, str(e)
    manager.register('three_rules', task_three_rules, interval_minutes=30, priority=4)
    
    # ── K2.6分析准确率验证（每天收盘后）──
    def task_verify_k26():
        if datetime.now().hour != 15 or datetime.now().minute > 30:
            return True, 'skip'
        from core.k26_analysis_logger import verify_accuracy
        r = verify_accuracy()
        return True, 'K2.6 acc=%d%% (%d/%d)' % (r['rate'], r['correct'], r['verified'])
    # DISABLED: not needed for v5.2/risk
    # DISABLED: verify_k26 (not affecting v5.2)

# 自动注册
_register_all_tasks()


def run_heartbeat_now():
    """执行所有到期的定时任务 — 从主心跳循环调用"""
    import logging
    log = logging.getLogger('heartbeat.runner')
    manager = get_heartbeat_manager()
    now = datetime.now()
    results = {}
    for name in manager.tasks:
        task = manager.tasks[name]
        if not task.enabled:
            continue
        if manager.should_run(name):
            try:
                r = manager.run_task(name)
                if r.get('status') == 'skipped':
                    pass  # 间隔未到,跳过
                else:
                    results[name] = r.get('status', '?')
            except Exception as e:
                results[name] = f'ERR:{e}'
    if results:
        log.info(f'Heartbeat ran {len(results)} tasks: {results}')
    return results
