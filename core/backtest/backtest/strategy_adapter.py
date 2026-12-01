"""
策略适配器

职责：
1. 将现有10大选股策略适配为回测信号
2. 统一策略接口规范

适配的策略：
1. 放量突破: 涨3-7%+放量超均量2倍+站上MA20
2. 均线多头: MA5>MA10>MA20>MA60+MACD零轴上
3. 超跌反弹: 近10日跌>15%+RSI<30+今日-1%~3%
4. 板块龙头: 板块涨幅前3+领涨股+主力流入
5. 主力吸筹: 主力净流入>5000万+连续3日流入
6. 北向青眉: 北向资金持续流入
7. 融资加仓: 融资余额增加+主力流入
8. 板块共振: 板块大涨+个股突破
9. 连板股扩散: 连板股板块+同板块低位股
10. 同板块优选: 热点板块内选最优标的
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
import numpy as np
from typing import List, Dict, Callable

from core.tushare_client import ts_call
from core.indicators import calc_ma_series, calc_macd_series, calc_rsi_series


class StrategyAdapter:
    """策略适配器"""
    
    STRATEGY_NAMES = {
        1: '放量突破',
        2: '均线多头',
        3: '超跌反弹',
        4: '板块龙头',
        5: '主力吸筹',
        6: '北向青眉',
        7: '融资加仓',
        8: '板块共振',
        9: '连板股扩散',
        10: '同板块优选',
    }
    
    def __init__(self):
        self._cache = {}
        
    def get_strategy(self, strategy_id: int) -> Callable:
        """获取策略函数"""
        method = getattr(self, f'_strategy_{strategy_id}', None)
        if method is None:
            raise ValueError(f'策略{strategy_id}不存在')
        return method
    
    def _prepare_data(self, daily_df: pd.DataFrame) -> pd.DataFrame:
        """预处理数据，计算技术指标"""
        if daily_df.empty:
            return daily_df
            
        df = daily_df.copy()
        
        # 计算均线
        df['ma5'] = df['close'].rolling(5).mean()
        df['ma10'] = df['close'].rolling(10).mean()
        df['ma20'] = df['close'].rolling(20).mean()
        df['ma60'] = df['close'].rolling(60).mean()
        
        # 成交量均线
        df['vol_ma5'] = df['vol'].rolling(5).mean()
        
        # 计算RSI（简化版）
        delta = df['close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        rs = gain / loss
        df['rsi14'] = 100 - (100 / (1 + rs))
        
        return df
    
    # ============ 策略1: 放量突破 ============
    def _strategy_1(self, trade_date: str, daily_df: pd.DataFrame) -> List[Dict]:
        """
        放量突破策略
        条件：
        - 涨3-7%
        - 放量 > 5日均量 × 2
        - 站上MA20
        - 换手3-15%
        - 市值 > 30亿
        """
        signals = []
        
        for _, row in daily_df.iterrows():
            ts_code = row['ts_code']
            pct_chg = row.get('pct_chg', 0)
            vol = row.get('vol', 0)
            close = row.get('close', 0)
            turnover_rate = row.get('turnover_rate', 0)
            total_mv = row.get('total_mv', 0)
            
            # 判断条件
            if not (3 <= pct_chg <= 7):
                continue
                
            if total_mv < 300000:  # 30亿
                continue
                
            if not (3 <= turnover_rate <= 15):
                continue
            
            # 获取历史数据计算均量
            try:
                hist = ts_call('daily', ts_code=ts_code, 
                              end_date=trade_date, 
                              limit=10,
                              fields='trade_date,vol,close')
                if len(hist) < 5:
                    continue
                    
                vol_ma5 = hist['vol'].head(5).mean()
                ma20 = hist['close'].head(20).mean() if len(hist) >= 20 else hist['close'].mean()
                
                # 放量判断
                if vol < vol_ma5 * 2:
                    continue
                    
                # 站上MA20判断
                if close <= ma20:
                    continue
                    
                signals.append({
                    'ts_code': ts_code,
                    'action': 'buy',
                    'strategy': 1,
                    'weight': 1.0,
                    'reason': f'放量突破: 涨{pct_chg:.1f}%, 量比{vol/vol_ma5:.1f}'
                })
            except Exception:
                continue
                
        return signals[:3]  # 最多3只
    
    # ============ 策略2: 均线多头 ============
    def _strategy_2(self, trade_date: str, daily_df: pd.DataFrame) -> List[Dict]:
        """
        均线多头策略
        条件：
        - MA5 > MA10 > MA20 > MA60
        - 股价在MA5上方
        - MACD零轴上
        - 近5日涨幅 < 15%（避免追高）
        """
        signals = []
        
        for _, row in daily_df.iterrows():
            ts_code = row['ts_code']
            
            try:
                # 获取60日历史数据
                hist = ts_call('daily', ts_code=ts_code,
                              end_date=trade_date,
                              limit=70,
                              fields='trade_date,close,open,high,low,vol')
                if len(hist) < 60:
                    continue
                    
                hist = hist.sort_values('trade_date')
                
                # 计算均线
                hist['ma5'] = hist['close'].rolling(5).mean()
                hist['ma10'] = hist['close'].rolling(10).mean()
                hist['ma20'] = hist['close'].rolling(20).mean()
                hist['ma60'] = hist['close'].rolling(60).mean()
                
                latest = hist.iloc[-1]
                close = latest['close']
                ma5, ma10, ma20, ma60 = latest['ma5'], latest['ma10'], latest['ma20'], latest['ma60']
                
                # 检查均线多头
                if not (ma5 > ma10 > ma20 > ma60):
                    continue
                    
                # 检查股价在MA5上方
                if close <= ma5:
                    continue
                    
                # 检查近5日涨幅
                price_5d_ago = hist.iloc[-6]['close'] if len(hist) >= 6 else hist.iloc[0]['close']
                gain_5d = (close - price_5d_ago) / price_5d_ago * 100
                if gain_5d > 15:
                    continue
                
                signals.append({
                    'ts_code': ts_code,
                    'action': 'buy',
                    'strategy': 2,
                    'weight': 1.0,
                    'reason': f'均线多头: MA5={ma5:.2f}, MA20={ma20:.2f}'
                })
            except Exception:
                continue
                
        return signals[:3]
    
    # ============ 策略3: 超跌反弹 ============
    def _strategy_3(self, trade_date: str, daily_df: pd.DataFrame) -> List[Dict]:
        """
        超跌反弹策略
        条件：
        - 近10日跌 > 15%
        - 今日涨跌 -1% ∼ +3%
        - 今日量 > 昨日量
        - RSI(6) < 30
        - 市值 > 50亿
        """
        signals = []
        
        for _, row in daily_df.iterrows():
            ts_code = row['ts_code']
            pct_chg = row.get('pct_chg', 0)
            vol = row.get('vol', 0)
            total_mv = row.get('total_mv', 0)
            
            if total_mv < 500000:  # 50亿
                continue
                
            if not (-1 <= pct_chg <= 3):
                continue
            
            try:
                # 获取20日历史数据
                hist = ts_call('daily', ts_code=ts_code,
                              end_date=trade_date,
                              limit=20,
                              fields='trade_date,close,vol')
                if len(hist) < 15:
                    continue
                    
                hist = hist.sort_values('trade_date')
                
                # 计算近10日跌幅
                close_now = hist.iloc[-1]['close']
                close_10d_ago = hist.iloc[-11]['close'] if len(hist) >= 11 else hist.iloc[0]['close']
                drop_10d = (close_now - close_10d_ago) / close_10d_ago * 100
                
                if drop_10d > -15:
                    continue
                
                # 检查量能
                vol_today = hist.iloc[-1]['vol']
                vol_yesterday = hist.iloc[-2]['vol']
                if vol_today <= vol_yesterday:
                    continue
                
                # 计算RSI(6)
                closes = hist['close'].tail(7)
                if len(closes) < 7:
                    continue
                    
                deltas = closes.diff().dropna()
                gains = deltas[deltas > 0].mean() if len(deltas[deltas > 0]) > 0 else 0
                losses = abs(deltas[deltas < 0].mean()) if len(deltas[deltas < 0]) > 0 else 0
                
                if losses == 0:
                    rsi = 100
                else:
                    rs = gains / losses
                    rsi = 100 - (100 / (1 + rs))
                
                if rsi >= 30:
                    continue
                
                signals.append({
                    'ts_code': ts_code,
                    'action': 'buy',
                    'strategy': 3,
                    'weight': 1.0,
                    'reason': f'超跌反弹: 10日跌{drop_10d:.1f}%, RSI={rsi:.1f}'
                })
            except Exception:
                continue
                
        return signals[:3]
    
    # ============ 策略4: 板块龙头 ============
    def _strategy_4(self, trade_date: str, daily_df: pd.DataFrame) -> List[Dict]:
        """
        板块龙头策略
        条件：
        - 板块涨幅前3
        - 领涨股
        - 主力流入为正
        """
        # 板块龙头需要板块数据，在日线级回测中简化处理
        # 返回涨幅最大的几只
        signals = []
        
        # 按涨幅排序
        sorted_df = daily_df.sort_values('pct_chg', ascending=False)
        
        for _, row in sorted_df.head(20).iterrows():
            ts_code = row['ts_code']
            pct_chg = row.get('pct_chg', 0)
            
            if pct_chg < 5:  # 至少涨5%
                continue
                
            signals.append({
                'ts_code': ts_code,
                'action': 'buy',
                'strategy': 4,
                'weight': 1.0,
                'reason': f'板块龙头: 涨{pct_chg:.1f}%'
            })
            
        return signals[:3]
    
    # ============ 策略5: 主力吸筹 ============
    def _strategy_5(self, trade_date: str, daily_df: pd.DataFrame) -> List[Dict]:
        """
        主力吸筹策略
        条件：
        - 主力净流入 > 5000万
        - 连续3日流入
        - 涨幅 < 5%
        - 股价在60日线上方
        """
        signals = []
        
        for _, row in daily_df.iterrows():
            ts_code = row['ts_code']
            pct_chg = row.get('pct_chg', 0)
            
            if pct_chg >= 5:
                continue
            
            try:
                # 获取5日资金流向
                mf = ts_call('moneyflow', ts_code=ts_code, 
                            end_date=trade_date, limit=5)
                if len(mf) < 3:
                    continue
                    
                mf = mf.sort_values('trade_date')
                
                # 检查连续3日流入
                net_mf = mf['net_mf_amount'].astype(float)
                if not all(net_mf.tail(3) > 5000000):  # 5000万
                    continue
                
                # 检查股价在60日线上方
                hist = ts_call('daily', ts_code=ts_code,
                              end_date=trade_date,
                              limit=65,
                              fields='close')
                if len(hist) < 60:
                    continue
                    
                ma60 = hist['close'].mean()
                close_now = hist.iloc[0]['close']
                
                if close_now <= ma60:
                    continue
                
                signals.append({
                    'ts_code': ts_code,
                    'action': 'buy',
                    'strategy': 5,
                    'weight': 1.0,
                    'reason': f'主力吸筹: 3日流入{net_mf.tail(3).sum()/10000:.0f}万'
                })
            except Exception:
                continue
                
        return signals[:3]
    
    # ============ 策略6-10: 简化版本 ============
    def _strategy_6(self, trade_date: str, daily_df: pd.DataFrame) -> List[Dict]:
        """北向青眉 - 简化版：使用涨幅和成交量作为代理"""
        return self._strategy_4(trade_date, daily_df)  # 暂时复用龙头策略
    
    def _strategy_7(self, trade_date: str, daily_df: pd.DataFrame) -> List[Dict]:
        """融资加仓 - 简化版"""
        return self._strategy_5(trade_date, daily_df)  # 暂时复用主力吸筹
    
    def _strategy_8(self, trade_date: str, daily_df: pd.DataFrame) -> List[Dict]:
        """板块共振 - 简化版"""
        return self._strategy_1(trade_date, daily_df)  # 复用放量突破
    
    def _strategy_9(self, trade_date: str, daily_df: pd.DataFrame) -> List[Dict]:
        """连板股扩散 - 简化版"""
        return self._strategy_4(trade_date, daily_df)  # 复用龙头
    
    def _strategy_10(self, trade_date: str, daily_df: pd.DataFrame) -> List[Dict]:
        """同板块优选 - 简化版"""
        return self._strategy_1(trade_date, daily_df)  # 复用放量突破
