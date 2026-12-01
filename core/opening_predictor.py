# -*- coding: utf-8 -*-
"""
开盘预判引擎 — 9:00盘前预判今日走势方向
三层因子: 隔夜情绪 + 上证50映射 + 缺口回补率
输出一句话方向判断
"""
import sqlite3
from datetime import datetime, timedelta

DB = './data/openclaw.db'

def predict_opening_direction() -> dict:
    now = datetime.now()
    factors = {}
    scores = {}
    
    db = sqlite3.connect(DB, timeout=5)
    db.row_factory = sqlite3.Row
    
    # ====== 因子1: 隔夜情绪 (权重35%) — 走API不走缓存 ======
    try:
        from core.sentiment_source import get_market_mood
        mood = get_market_mood()
        
        if mood and isinstance(mood, dict):
            # 取综合情绪分
            overall = mood.get('score', mood.get('value', 0))
            if isinstance(overall, (int, float)) and overall > 0:
                if overall > 10: overall = overall / 10
                factors['sentiment_score'] = round(overall, 1)
                factors['sentiment_source'] = 'API-live'
                
                if overall >= 7:
                    scores['sentiment'] = +2
                elif overall <= 4:
                    scores['sentiment'] = -2
                else:
                    scores['sentiment'] = 0
            else:
                scores['sentiment'] = 0
                factors['sentiment_available'] = False
        else:
            scores['sentiment'] = 0
            factors['sentiment_available'] = False
    except Exception as e:
        # 回退到DB缓存
        try:
            sent_rows = db.execute("""
                SELECT level, score FROM daily_sentiment 
                WHERE date >= date('now','-2 days') ORDER BY date DESC LIMIT 1
            """).fetchone()
            if sent_rows and sent_rows['score']:
                factors['sentiment_score'] = sent_rows['score']
                factors['sentiment_source'] = 'DB-fallback'
                scores['sentiment'] = +1 if sent_rows['score'] >= 7 else (-1 if sent_rows['score'] <= 4 else 0)
            else:
                scores['sentiment'] = 0
        except:
            scores['sentiment'] = 0
            factors['sentiment_error'] = str(e)
    
    # ====== 因子2: 美股隔夜表现 (权重25%) ======
    try:
        us_score = 0
        us_headlines = []
        
        # 主: web_search获取美股收盘数据
        try:
            import subprocess, json as j
            r = subprocess.run(
                ['python', './skills/bailian-web-search/scripts/websearch.py',
                 '美股今日收盘 道琼斯 纳斯达克 标普500 涨跌幅', '--count', '3'],
                capture_output=True, text=True, timeout=15, cwd='.'
            )
            if r.returncode == 0 and r.stdout:
                text = r.stdout
                if '涨' in text and '跌' not in text[:100]:
                    us_score += 2
                elif '跌' in text:
                    us_score -= 1
                if '大涨' in text or '涨超' in text:
                    us_score += 1
                if '暴跌' in text:
                    us_score -= 2
                us_headlines.append('[搜索] 美股收盘数据已获取')
        except:
            pass
        
        # 辅: API实时新闻拉美股相关(情绪补充)
        try:
            from core.news_source import get_market_news
            news = get_market_news(500)
            for n in news:
                title = n.get('title','')
                if any(kw in title for kw in ['美股','纳斯达克','标普','道琼斯','纳指','道指','美联储']):
                    us_headlines.append(title[:100])
                    if '涨' in title: us_score += 1
                    if '跌' in title: us_score -= 1
                    if '新高' in title: us_score += 1
                    if '暴跌' in title: us_score -= 2
                    if len(us_headlines) >= 5: break
        except:
            pass
        
        factors['us_news_count'] = len(us_headlines)
        factors['us_headline'] = us_headlines[0] if us_headlines else '-'
        factors['us_source'] = 'search+API'
        
        # 归一化
        if us_score >= 3:
            scores['external'] = +2
        elif us_score >= 1:
            scores['external'] = +1
        elif us_score <= -3:
            scores['external'] = -2
        elif us_score <= -1:
            scores['external'] = -1
        else:
            scores['external'] = 0
            
    except Exception as e:
        scores['external'] = 0
        factors['us_error'] = str(e)
    
    # ====== 因子3: 监控池缺口回补率 (权重40%) ======
    try:
        gap_stats = _calc_gap_fill_rate(db)
        factors.update(gap_stats)
        
        fill_rate = gap_stats.get('fill_rate_30d', 0.5)
        if fill_rate >= 0.7:
            scores['gap'] = +2
        elif fill_rate >= 0.5:
            scores['gap'] = +1
        elif fill_rate <= 0.3:
            scores['gap'] = -1
        else:
            scores['gap'] = 0
    except:
        scores['gap'] = 0
    
    db.close()
    
    # ====== 综合判断 ======
    total = (scores.get('sentiment',0) * 0.35 + 
             scores.get('external',0) * 0.25 + 
             scores.get('gap',0) * 0.40)
    confidence = min(90, max(20, int((abs(total) + 1) / 3 * 100)))
    
    if total >= 1.0:
        direction = '低开高走'
        advice = '开盘不要急着卖，等10:00确认方向'
    elif total <= -1.0:
        direction = '高开低走'
        advice = '开盘可考虑减仓，别追高'
    else:
        direction = '不确定'
        confidence = 30
        advice = '信号中性，等开盘30分钟再看'
    
    return {
        'direction': direction,
        'confidence': confidence,
        'total_score': round(total, 1),
        'factors': factors,
        'scores': dict(scores),
        'advice': advice,
        'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }


def _calc_gap_fill_rate(db) -> dict:
    """用监控池股票近30日计算缺口回补率"""
    try:
        from core.business_store import active_watchlist_codes
        codes = [(code,) for code in active_watchlist_codes()[:15]]
        if not codes:
            return {'fill_rate_30d': 0.5, 'sample_size': 0}
        
        total_gaps = 0
        total_filled = 0
        
        for (code,) in codes:
            rows = db.execute("""
                SELECT open, close, pre_close FROM cache_daily 
                WHERE code=? ORDER BY trade_date DESC LIMIT 30
            """, (code,)).fetchall()
            
            for r in rows:
                if r['pre_close'] is None or r['pre_close'] == 0: continue
                gap_pct = (r['open'] - r['pre_close']) / r['pre_close'] * 100
                if abs(gap_pct) < 0.3: continue
                
                total_gaps += 1
                close_pct = (r['close'] - r['pre_close']) / r['pre_close'] * 100
                if (gap_pct > 0 and close_pct < 0) or (gap_pct < 0 and close_pct > 0):
                    total_filled += 1
        
        rate = total_filled / total_gaps if total_gaps > 0 else 0.5
        return {
            'fill_rate_30d': round(rate, 2),
            'gaps_30d': total_gaps,
            'filled_30d': total_filled,
            'sample_size': len(codes)
        }
    except:
        return {'fill_rate_30d': 0.5}


def format_prediction_message(result: dict) -> str:
    f = result['factors']
    d = result['direction']
    c = result['confidence']
    emoji = '🔴' if d == '高开低走' else ('🟢' if d == '低开高走' else '🟡')
    
    us_str = f"{f.get('us_news_count', 0)}条美股新闻"
    us_headline = f.get('us_headline', '-')
    if len(us_headline) > 60:
        us_headline = us_headline[:57] + '...'
    
    sent_str = f"{f.get('sentiment_score', '-')}分" if f.get('sentiment_score') is not None else '暂无'
    
    msg = f"""{emoji} 盘前预判 | 今日方向: {d}(信心{c}%)

依据:
  · 隔夜情绪: {sent_str} (变化{f.get('sentiment_delta', '-')})
  · 美股隔夜: {us_headline}
  · 缺口回补率: {f.get('fill_rate_30d', 0.5)*100:.0f}% ({f.get('filled_30d', 0)}/{f.get('gaps_30d', 0)}次)
"""
    
    if result['total_score'] > 0:
        msg += f"\n💡 {result['advice']}"
    
    return msg
