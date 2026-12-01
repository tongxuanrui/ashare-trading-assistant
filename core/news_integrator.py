"""
新闻监控整合模块 — 接入财联社/东方财富新闻采集

整合自 E:\agent开发内容 的改造内容：
1. news_collector.py - 新闻采集层（财联社/东方财富）
2. database.py - news_feed表存储

使用方式：
    from core.news_integrator import check_news_for_push
    messages = check_news_for_push()
    for msg in messages:
        send_feishu(msg)
"""

import os
import sys
import json
import sqlite3
from datetime import datetime, timedelta
from typing import List, Dict, Optional

# 添加项目路径
WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, WORKSPACE)

# 数据库路径 - 使用环境变量或默认值
from core.database import DB_PATH


class NewsMonitor:
    """新闻监控整合类"""
    
    def __init__(self):
        self.db_path = str(DB_PATH)
        self.last_check = None
        self._news_collector = None
        
    def _get_collector(self):
        """延迟加载news_collector"""
        if self._news_collector is None:
            try:
                from core.news_collector import get_recent_news, filter_high_impact
                self._news_collector = {
                    'get_recent_news': get_recent_news,
                    'filter_high_impact': filter_high_impact
                }
            except Exception as e:
                print(f"[WARN] news_collector加载失败: {e}")
                self._news_collector = {}
        return self._news_collector
        
    def get_watchlist(self) -> List[str]:
        """从数据库获取监控股票列表"""
        try:
            from core.business_store import active_watchlist_pairs
            watchlist = []
            for code, _ in active_watchlist_pairs():
                # 统一格式
                if '.' not in code:
                    if code.startswith('6'):
                        code = f"{code}.SH"
                    else:
                        code = f"{code}.SZ"
                watchlist.append(code)
            
            return watchlist
        except Exception as e:
            print(f"[WARN] 从DB获取监控列表失败，使用fallback: {e}")
            # fallback到硬编码
            return [
                '600010.SH', '002261.SZ', '600206.SH', '000762.SZ', '300170.SZ',
                '600536.SH', '603019.SH', '600595.SH', '002896.SZ', '601899.SH'
            ]
    
    def get_high_impact_news(self, min_score: int = 60, hours: int = 2) -> List[Dict]:
        """
        获取高影响度新闻
        
        优先从news_collector实时获取，失败则从DB读取
        
        Args:
            min_score: 最低影响分（默认60=high级别）
            hours: 最近几小时的新闻
        """
        # 尝试从news_collector实时获取
        collector = self._get_collector()
        if collector and 'get_recent_news' in collector:
            try:
                get_recent = collector['get_recent_news']
                filter_high = collector.get('filter_high_impact')
                
                # 获取最近新闻
                all_news = get_recent(hours=hours)
                
                # 过滤高影响
                if filter_high:
                    high_news = filter_high(all_news, min_score=min_score)
                else:
                    high_news = [n for n in all_news if n.get('impact_score', 0) >= min_score]
                
                # 转换为统一格式
                news_list = []
                for item in high_news:
                    news_list.append({
                        'id': item.get('news_id', ''),
                        'title': item.get('title', ''),
                        'content': item.get('content', '')[:200] + '...' if len(item.get('content', '')) > 200 else item.get('content', ''),
                        'source': item.get('source', ''),
                        'publish_time': item.get('pub_time', ''),
                        'impact_score': item.get('impact_score', 0),
                        'impact_level': item.get('impact_level', 'low'),
                        'sentiment': item.get('sentiment', 'neutral'),
                        'related_codes': item.get('related_codes', []),
                    })
                
                if news_list:
                    return news_list
            except Exception as e:
                print(f"[WARN] 实时获取新闻失败，回退到DB: {e}")
        
        # 从DB读取
        return self._get_news_from_db(min_score, hours)
    
    def _get_news_from_db(self, min_score: int = 60, hours: int = 2) -> List[Dict]:
        """从数据库获取新闻 - 使用 news_feed 表"""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            since = datetime.now() - timedelta(hours=hours)
            since_str = since.strftime('%Y-%m-%d %H:%M:%S')
            
            # 使用 news_feed 表（实际存在的表）
            cursor.execute("""
                SELECT id, title, content, source, publish_time, 
                       impact_score, related_stocks, sentiment, url, created_at
                FROM news_feed 
                WHERE impact_score >= ? 
                AND (publish_time >= ? OR created_at >= ?)
                ORDER BY impact_score DESC, COALESCE(publish_time, created_at) DESC
                LIMIT 10
            """, (min_score, since_str, since_str))
            
            rows = cursor.fetchall()
            
            news_list = []
            for row in rows:
                related = row['related_stocks']
                if isinstance(related, str):
                    related = related.split(',') if related else []
                
                content = row['content'] or ''
                
                news_list.append({
                    'id': row['id'],
                    'title': row['title'],
                    'content': content[:200] + '...' if len(content) > 200 else content,
                    'source': row['source'],
                    'publish_time': row['publish_time'] or row['created_at'],
                    'impact_score': row['impact_score'] or 0,
                    'impact_level': 'high' if (row['impact_score'] or 0) >= 70 else 'medium',
                    'sentiment': row['sentiment'] or 'neutral',
                    'related_codes': related,
                })
            
            conn.close()
            return news_list
            
        except Exception as e:
            print(f"[ERROR] 从DB获取新闻失败: {e}")
            return []
    
    def filter_relevant_news(self, news_list: List[Dict]) -> List[Dict]:
        """过滤与监控池相关的新闻"""
        watchlist = self.get_watchlist()
        watchlist_codes = [c.split('.')[0] for c in watchlist]  # 去掉后缀
        
        relevant = []
        for news in news_list:
            # 检查相关股票
            related = news.get('related_codes', [])
            for stock in related:
                code = stock.split('.')[0] if '.' in stock else stock
                if code in watchlist_codes:
                    news['matched_stock'] = stock
                    relevant.append(news)
                    break
            
            # 宏观/政策类新闻（impact_score>=70）全推
            if news.get('impact_score', 0) >= 70 and not news.get('matched_stock'):
                relevant.append(news)
                    
        return relevant
    
    def format_for_push(self, news: Dict) -> str:
        """格式化为飞书推送文本（无Markdown表格格式）"""
        sentiment_emoji = {
            'positive': '📈',
            'negative': '📉',
            'neutral': '➖'
        }.get(news['sentiment'], '➖')
        
        level = news.get('impact_level', 'low')
        impact_emoji = {
            'critical': '🔴',
            'high': '🟠',
            'medium': '🟡',
            'low': '⚪'
        }.get(level, '⚪')
        
        text = f"""
{impact_emoji} 重要新闻 {sentiment_emoji}
━━━━━━━━━━━━━━━━━━━━━
📰 {news['title']}

💡 {news['content'][:150]}...

📊 影响度: {news['impact_score']}分 | 情绪: {news['sentiment']}
⏰ {news['publish_time']}
"""
        if news.get('matched_stock'):
            text += f"\n📌 涉及监控股: {news['matched_stock']}"
        
        return text
    
    def check_news(self) -> List[Dict]:
        """
        主入口：检查新闻并返回需要推送的
        
        Returns:
            需要推送的新闻列表
        """
        # 获取高影响新闻（>=60分，最近2小时）
        high_impact = self.get_high_impact_news(min_score=60, hours=2)
        
        if not high_impact:
            return []
        
        # 过滤相关新闻
        relevant = self.filter_relevant_news(high_impact)
        
        # 标记为已处理
        self._mark_processed([n['id'] for n in relevant])
        
        return relevant
    
    def _mark_processed(self, news_ids: List[str]):
        """标记新闻为已处理 - 使用 news_feed 表"""
        if not news_ids:
            return
        
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 使用 news_feed 表的 is_pushed 字段
            placeholders = ','.join(['?' for _ in news_ids])
            cursor.execute(f"""
                UPDATE news_feed SET is_pushed = 1 
                WHERE id IN ({placeholders})
            """, news_ids)
            
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[ERROR] 标记已处理失败: {e}")


def check_news_for_push() -> List[str]:
    """
    检查新闻并返回格式化后的推送文本列表
    
    Returns:
        可直接推送的文本列表
    """
    monitor = NewsMonitor()
    news_list = monitor.check_news()
    
    if not news_list:
        return []
    
    return [monitor.format_for_push(news) for news in news_list]


def get_watchlist_from_db() -> List[Dict]:
    """
    从数据库获取监控股票列表（替代HEARTBEAT.md硬编码）
    
    Returns:
        [{'code': '600010.SH', 'name': '包钢股份', 'sector': '钢铁'}, ...]
    """
    try:
        from core.business_store import active_watchlist_pairs
        watchlist = []
        for code, name in active_watchlist_pairs():
            # 统一格式
            if '.' not in code:
                if code.startswith('6'):
                    code = f"{code}.SH"
                else:
                    code = f"{code}.SZ"
            
            watchlist.append({
                'code': code,
                'name': name,
                'sector': '',
                'reason': ''
            })
        return watchlist
        
    except Exception as e:
        print(f"[WARN] 从DB获取监控列表失败，使用fallback: {e}")
        # fallback
        return [
            {'code': '600010.SH', 'name': '包钢股份', 'sector': '钢铁'},
            {'code': '002261.SZ', 'name': '拓维信息', 'sector': 'AI算力'},
            {'code': '600206.SH', 'name': '有研新材', 'sector': '固态电池'},
            {'code': '000762.SZ', 'name': '西藏矿业', 'sector': '锂矿'},
            {'code': '300170.SZ', 'name': '汉得信息', 'sector': 'AI应用'},
            {'code': '600536.SH', 'name': '中国软件', 'sector': '信创'},
            {'code': '603019.SH', 'name': '中科曙光', 'sector': '算力'},
            {'code': '600595.SH', 'name': '中孚实业', 'sector': '有色'},
            {'code': '002896.SZ', 'name': '中大力德', 'sector': '机器人'},
            {'code': '601899.SH', 'name': '紫金矿业', 'sector': '有色'},
        ]


def get_holdings_from_db() -> List[Dict]:
    """
    从数据库获取当前持仓（从holdings表计算最新持仓）
    
    Returns:
        [{'code': '600010.SH', 'name': '包钢股份', 'shares': 1000, 'cost_price': 2.5}, ...]
    """
    try:
        from core.l2_pg import fetchall_dict
        rows = fetchall_dict("""
            SELECT code, name, action, quantity, price, cost_price, total_after, ts
            FROM holdings 
            ORDER BY ts DESC
        """)
        
        # 按code分组，取最新记录
        latest = {}
        for row in rows:
            code = row['code']
            if code not in latest:
                latest[code] = {
                    'code': code,
                    'name': row['name'],
                    'shares': row['total_after'] or 0,
                    'cost_price': row['cost_price'] or row['price'],
                }
        
        # 过滤出还有持仓的
        holdings = []
        for code, info in latest.items():
            if info['shares'] > 0:
                # 统一格式
                if '.' not in code:
                    if code.startswith('6'):
                        code = f"{code}.SH"
                    else:
                        code = f"{code}.SZ"
                    info['code'] = code
                holdings.append(info)
        
        return holdings
        
    except Exception as e:
        print(f"[WARN] 从DB获取持仓失败: {e}")
        return []


if __name__ == '__main__':
    # 测试
    print("新闻监控测试")
    print(f"数据库路径: {DB_PATH}")
    
    monitor = NewsMonitor()
    watchlist = monitor.get_watchlist()
    print(f"\n监控股票: {watchlist}")
    
    news = monitor.check_news()
    print(f"\n高影响新闻: {len(news)}条")
    
    for n in news:
        print(f"\n{monitor.format_for_push(n)}")
