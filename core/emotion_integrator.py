"""
情绪分析集成模块
将情绪分析整合到选股、分析、预警等流程
"""
import logging
from typing import Dict, Optional, List, Any
from datetime import datetime, timedelta

from services.emotion.emotion_client import get_emotion_client, analyze_news
import json
from core.database import get_conn

logger = logging.getLogger(__name__)


class EmotionIntegrator:
    """情绪分析集成器"""
    
    def __init__(self):
        self.client = get_emotion_client()
    
    def analyze_news_and_store(self, news_id: int, title: str, 
                               content: str = '', symbol: str = None) -> Optional[Dict]:
        """
        分析新闻情绪并存储到数据库
        
        Args:
            news_id: 新闻ID
            title: 新闻标题
            content: 新闻内容
            symbol: 关联股票代码
        """
        try:
            # 调用情绪分析 API
            result = analyze_news(title, content, symbol)
            
            if not result:
                return None
            
            # 存储到数据库
            with get_conn() as conn:
                cursor = conn.cursor()
                
                cursor.execute("""
                    INSERT OR REPLACE INTO news_emotion (
                        news_id, emotion_score, emotion_label, 
                        confidence, keywords, sentiment, analyzed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    news_id,
                    result.get('emotion_score'),
                    result.get('emotion_label'),
                    result.get('confidence'),
                    json.dumps(result.get('keywords', [])),
                    result.get('sentiment'),
                    result.get('analyzed_at')
                ))
                
                conn.commit()
            
            logger.info(f"新闻 {news_id} 情绪分析已存储: {result.get('emotion_label')}")
            return result
            
        except Exception as e:
            logger.error(f"分析新闻情绪失败: {e}")
            return None
    
    def get_market_emotion_summary(self) -> Dict[str, Any]:
        """
        获取市场情绪汇总
        
        Returns:
            {
                'market_emotion': 45,        # 整体情绪指数 0-100
                'emotion_label': '中性偏空',
                'emotion_trend': 'down',      # up/down/flat
                'sector_emotion': {...},      # 板块情绪
                'extreme_signal': None,       # panic/greed/null
                'updated_at': datetime
            }
        """
        try:
            with get_conn() as conn:
                cursor = conn.cursor()
                
                # 获取最近2小时的新闻情绪
                two_hours_ago = (datetime.now() - timedelta(hours=2)).isoformat()
                
                cursor.execute("""
                    SELECT AVG(emotion_score) as avg_score,
                           COUNT(*) as news_count,
                           sentiment
                    FROM news_emotion ne
                    JOIN news_feed nf ON ne.news_id = nf.id
                    WHERE ne.analyzed_at > ?
                    GROUP BY sentiment
                """, (two_hours_ago,))
                
                rows = cursor.fetchall()
            
            if not rows:
                return self._default_emotion()
            
            # 计算加权情绪分数
            total_score = 0
            total_count = 0
            sentiment_dist = {}
            
            for row in rows:
                avg_score, count, sentiment = row
                if avg_score:
                    total_score += avg_score * count
                    total_count += count
                    sentiment_dist[sentiment] = count
            
            if total_count == 0:
                return self._default_emotion()
            
            market_emotion = round(total_score / total_count)
            
            # 判断情绪趋势
            emotion_trend = self._calculate_trend(market_emotion)
            
            # 检测极端信号
            extreme_signal = None
            if market_emotion < 20:
                extreme_signal = 'panic'  # 极度恐慌
            elif market_emotion > 80:
                extreme_signal = 'greed'  # 极度贪婪
            
            return {
                'market_emotion': market_emotion,
                'emotion_label': self._score_to_label(market_emotion),
                'emotion_trend': emotion_trend,
                'sentiment_distribution': sentiment_dist,
                'extreme_signal': extreme_signal,
                'news_count': total_count,
                'updated_at': datetime.now().isoformat()
            }
            
        except Exception as e:
            logger.error(f"获取市场情绪汇总失败: {e}")
            return self._default_emotion()
    
    def get_stock_emotion(self, symbol: str, hours: int = 24) -> Optional[Dict]:
        """
        获取个股情绪
        
        Args:
            symbol: 股票代码
            hours: 时间窗口（小时）
        """
        try:
            conn = get_conn()
            cursor = conn.cursor()
            
            since = (datetime.now() - timedelta(hours=hours)).isoformat()
            
            cursor.execute("""
                SELECT AVG(emotion_score) as avg_score,
                       COUNT(*) as news_count,
                       AVG(confidence) as avg_confidence
                FROM news_emotion ne
                JOIN news_feed nf ON ne.news_id = nf.id
                WHERE nf.related_stocks LIKE ?
                  AND ne.analyzed_at > ?
            """, (f'%{symbol}%', since))
            
            row = cursor.fetchone()
            conn.close()
            
            if not row or row[0] is None:
                return None
            
            avg_score, news_count, avg_confidence = row
            
            return {
                'symbol': symbol,
                'emotion_score': round(avg_score),
                'emotion_label': self._score_to_label(avg_score),
                'news_count': news_count,
                'confidence': round(avg_confidence, 2) if avg_confidence else None,
                'time_window': f'{hours}h',
                'updated_at': datetime.now().isoformat()
            }
            
        except Exception as e:
            logger.error(f"获取个股情绪失败 {symbol}: {e}")
            return None
    
    def apply_emotion_to_strategy(self, strategy_score: float, 
                                   emotion_data: Dict) -> float:
        """
        根据情绪调整策略评分
        
        Args:
            strategy_score: 原策略评分
            emotion_data: 情绪数据
            
        Returns:
            调整后的评分
        """
        emotion_score = emotion_data.get('market_emotion', 50)
        extreme_signal = emotion_data.get('extreme_signal')
        
        adjusted_score = strategy_score
        
        # 极端情绪反向调整
        if extreme_signal == 'panic':
            # 极度恐慌时，超跌反弹策略加分
            adjusted_score += 2
        elif extreme_signal == 'greed':
            # 极度贪婪时，减仓策略加分，追高策略减分
            adjusted_score -= 1
        
        # 情绪与策略匹配度调整
        if emotion_score < 30 and strategy_score > 7:
            # 情绪差但策略评分高（逆势股），额外加分
            adjusted_score += 1
        elif emotion_score > 70 and strategy_score < 3:
            # 情绪好但策略评分低，可能是被错杀
            adjusted_score += 0.5
        
        return min(adjusted_score, 10)  # 最高10分
    
    def _score_to_label(self, score: float) -> str:
        """分数转标签"""
        if score >= 80:
            return '极度贪婪'
        elif score >= 60:
            return '乐观'
        elif score >= 40:
            return '中性'
        elif score >= 20:
            return '悲观'
        else:
            return '极度恐慌'
    
    def _calculate_trend(self, current_score: int) -> str:
        """计算情绪趋势"""
        try:
            conn = get_conn()
            cursor = conn.cursor()
            
            # 获取1小时前的情绪分数
            one_hour_ago = (datetime.now() - timedelta(hours=1)).isoformat()
            
            cursor.execute("""
                SELECT AVG(emotion_score) 
                FROM news_emotion 
                WHERE analyzed_at < ? 
                ORDER BY analyzed_at DESC 
                LIMIT 10
            """, (one_hour_ago,))
            
            row = cursor.fetchone()
            conn.close()
            
            if not row or row[0] is None:
                return 'flat'
            
            prev_score = row[0]
            diff = current_score - prev_score
            
            if diff > 5:
                return 'up'
            elif diff < -5:
                return 'down'
            else:
                return 'flat'
                
        except:
            return 'flat'
    
    def _default_emotion(self) -> Dict:
        """默认情绪数据"""
        return {
            'market_emotion': 50,
            'emotion_label': '中性',
            'emotion_trend': 'flat',
            'sentiment_distribution': {},
            'extreme_signal': None,
            'news_count': 0,
            'updated_at': datetime.now().isoformat()
        }


# 便捷函数
def get_emotion_integrator() -> EmotionIntegrator:
    """获取情绪分析集成器"""
    return EmotionIntegrator()


def get_current_market_emotion() -> Dict[str, Any]:
    """获取当前市场情绪"""
    integrator = get_emotion_integrator()
    return integrator.get_market_emotion_summary()


def get_stock_emotion(symbol: str, hours: int = 24) -> Optional[Dict]:
    """获取个股情绪"""
    integrator = get_emotion_integrator()
    return integrator.get_stock_emotion(symbol, hours)