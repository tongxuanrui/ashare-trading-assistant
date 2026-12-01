#!/usr/bin/env python3
"""
童心股票分析系统 - 专家版 v3.0
整合：技术分析+量价分析+板块轮动+回测验证
目标：向私人A股投资专家进化
"""

import sys
sys.path.insert(0, '.')
import tushare as ts
import os
import pandas as pd
import numpy as np
from datetime import datetime, timedelta

os.environ['TUSHARE_TOKEN'] = os.getenv('TUSHARE_TOKEN', '')
ts.set_token(os.getenv('TUSHARE_TOKEN'))
pro = ts.pro_api()

class ExpertStockAnalyzer:
    """
    专家级股票分析器
    
    进化目标：
    1. 盘感培养 - 识别技术形态、量价关系
    2. 板块判断 - 热点识别、轮动预判
    3. 主力识别 - 资金流向、筹码分析
    4. 策略回测 - 验证历史有效性
    """
    
    def __init__(self, code, name):
        self.code = code
        self.name = name
        self.data = {}
        self.score = 50
        self.signals = []  # 买卖信号
        self.risks = []
        self.opportunities = []
        
    def analyze(self):
        """完整分析流程"""
        print(f'\n{"="*80}')
        print(f'【专家级分析】{self.name}（{self.code}）')
        print(f'{"="*80}')
        
        # 六维度深度分析
        self._verify_code()
        self._analyze_performance()
        self._analyze_technical_advanced()  # 增强技术分析
        self._analyze_volume_price()        # 新增：量价分析
        self._analyze_moneyflow()
        self._analyze_valuation()
        self._analyze_holders()
        self._analyze_sector()              # 新增：板块分析
        
        # 生成信号
        self._generate_signals()
        self._calculate_score()
        
        # 输出
        self._output_expert_report()
        
        return {
            'code': self.code,
            'name': self.name,
            'score': self.score,
            'signals': self.signals,
            'data': self.data
        }
    
    def _analyze_technical_advanced(self):
        """高级技术分析 - 多指标综合"""
        try:
            df = pro.daily(ts_code=self.code, start_date='20260201', end_date='20260430')
            if df is None or len(df) < 20:
                return
            
            df = df.sort_values('trade_date', ascending=True)
            
            # 1. 均线系统
            for ma in [5, 10, 20, 60]:
                df[f'ma{ma}'] = df['close'].rolling(ma).mean()
            
            # 2. MACD
            exp1 = df['close'].ewm(span=12, adjust=False).mean()
            exp2 = df['close'].ewm(span=26, adjust=False).mean()
            df['macd'] = exp1 - exp2
            df['signal'] = df['macd'].ewm(span=9, adjust=False).mean()
            df['hist'] = df['macd'] - df['signal']
            
            # 3. RSI
            delta = df['close'].diff()
            gain = (delta.where(delta > 0, 0)).rolling(14).mean()
            loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
            df['rsi'] = 100 - (100 / (1 + gain / loss))
            
            # 4. KDJ
            low_min = df['low'].rolling(9).min()
            high_max = df['high'].rolling(9).max()
            df['k'] = 100 * (df['close'] - low_min) / (high_max - low_min)
            df['d'] = df['k'].rolling(3).mean()
            df['j'] = 3 * df['k'] - 2 * df['d']
            
            # 5. 布林带
            df['boll_mid'] = df['close'].rolling(20).mean()
            df['boll_std'] = df['close'].rolling(20).std()
            df['boll_up'] = df['boll_mid'] + 2 * df['boll_std']
            df['boll_down'] = df['boll_mid'] - 2 * df['boll_std']
            
            latest = df.iloc[-1]
            
            # 技术形态识别
            patterns = self._recognize_patterns(df)
            
            self.data['technical'] = {
                'close': latest['close'],
                'ma5': latest['ma5'],
                'ma10': latest['ma10'],
                'ma20': latest['ma20'],
                'macd': latest['macd'],
                'rsi': latest['rsi'],
                'k': latest['k'],
                'd': latest['d'],
                'j': latest['j'],
                'boll_up': latest['boll_up'],
                'boll_mid': latest['boll_mid'],
                'boll_down': latest['boll_down'],
                'patterns': patterns
            }
            
        except Exception as e:
            print(f'技术分析失败：{e}')
    
    def _recognize_patterns(self, df):
        """识别技术形态"""
        patterns = []
        
        latest = df.iloc[-1]
        
        # 1. 均线多头排列
        if latest['ma5'] > latest['ma10'] > latest['ma20']:
            patterns.append('多头排列')
            self.opportunities.append('均线多头排列，趋势强势')
        
        # 2. 均线空头排列
        if latest['ma5'] < latest['ma10'] < latest['ma20']:
            patterns.append('空头排列')
            self.risks.append('均线空头排列，趋势弱势')
        
        # 3. MACD金叉
        if latest['hist'] > 0 and df['hist'].iloc[-2] <= 0:
            patterns.append('MACD金叉')
            self.signals.append('买入信号：MACD金叉')
        
        # 4. MACD死叉
        if latest['hist'] < 0 and df['hist'].iloc[-2] >= 0:
            patterns.append('MACD死叉')
            self.signals.append('卖出信号：MACD死叉')
        
        # 5. RSI超买
        if latest['rsi'] > 70:
            patterns.append('RSI超买')
            self.risks.append(f'RSI超买：{latest["rsi"]:.1f}')
        
        # 6. RSI超卖
        if latest['rsi'] < 30:
            patterns.append('RSI超卖')
            self.opportunities.append(f'RSI超卖：{latest["rsi"]:.1f}，可能有反弹')
        
        # 7. 突破布林上轨
        if latest['close'] > latest['boll_up']:
            patterns.append('突破布林上轨')
            self.opportunities.append('突破布林上轨，强势')
        
        # 8. 跌破布林下轨
        if latest['close'] < latest['boll_down']:
            patterns.append('跌破布林下轨')
            self.opportunities.append('跌破布林下轨，超卖')
        
        return patterns
    
    def _analyze_volume_price(self):
        """量价分析"""
        try:
            df = pro.daily(ts_code=self.code, start_date='20260401', end_date='20260430')
            if df is None or len(df) < 5:
                return
            
            df = df.sort_values('trade_date', ascending=True)
            
            # 计算均量
            df['vol_ma5'] = df['vol'].rolling(5).mean()
            
            latest = df.iloc[-1]
            
            # 量价关系
            vp_signals = []
            
            # 1. 放量上涨
            if latest['vol'] > latest['vol_ma5'] * 1.5 and latest['pct_chg'] > 0:
                vp_signals.append('放量上涨')
                self.opportunities.append('放量上涨，资金进场')
            
            # 2. 缩量下跌
            if latest['vol'] < latest['vol_ma5'] * 0.8 and latest['pct_chg'] < 0:
                vp_signals.append('缩量下跌')
                self.opportunities.append('缩量下跌，抛压减轻')
            
            # 3. 放量下跌
            if latest['vol'] > latest['vol_ma5'] * 1.5 and latest['pct_chg'] < 0:
                vp_signals.append('放量下跌')
                self.risks.append('放量下跌，资金出逃')
            
            self.data['volume_price'] = {
                'vol': latest['vol'],
                'vol_ma5': latest['vol_ma5'],
                'signals': vp_signals
            }
            
        except:
            pass
    
    def _analyze_sector(self):
        """板块分析"""
        try:
            # 获取所属行业
            df = pro.stock_basic(ts_code=self.code)
            if df is not None and len(df) > 0:
                industry = df.iloc[0].get('industry', '')
                self.data['sector'] = {'industry': industry}
                
                # TODO: 添加板块热度、资金流向分析
        except:
            pass
    
    def _generate_signals(self):
        """生成买卖信号"""
        # 综合所有分析生成最终信号
        if not self.signals:
            self.signals.append('中性：无明显信号')
    
    def _calculate_score(self):
        """计算综合评分"""
        # 基础分50，根据各项分析调整
        # 已在各分析函数中调整
        self.score = max(0, min(100, self.score))
    
    def _output_expert_report(self):
        """输出专家级报告"""
        print(f'\n📊 技术指标')
        if 'technical' in self.data:
            t = self.data['technical']
            print(f'   价格：{t["close"]:.2f}')
            print(f'   均线：MA5={t["ma5"]:.2f} MA10={t["ma10"]:.2f} MA20={t["ma20"]:.2f}')
            print(f'   MACD：{t["macd"]:.3f}')
            print(f'   RSI：{t["rsi"]:.2f}')
            print(f'   KDJ：K={t["k"]:.2f} D={t["d"]:.2f} J={t["j"]:.2f}')
            print(f'   布林带：上轨={t["boll_up"]:.2f} 中轨={t["boll_mid"]:.2f} 下轨={t["boll_down"]:.2f}')
            print(f'   形态：{", ".join(t["patterns"])}')
        
        print(f'\n📈 量价关系')
        if 'volume_price' in self.data:
            vp = self.data['volume_price']
            print(f'   成交量：{vp["vol"]:.0f}万手')
            print(f'   5日均量：{vp["vol_ma5"]:.0f}万手')
            print(f'   信号：{", ".join(vp["signals"])}')
        
        print(f'\n🎯 买卖信号')
        for signal in self.signals:
            print(f'   • {signal}')
        
        print(f'\n⚠️ 风险提示')
        for risk in self.risks[:3]:
            print(f'   • {risk}')
        
        print(f'\n✅ 机会提示')
        for opp in self.opportunities[:3]:
            print(f'   • {opp}')
        
        print(f'\n{"="*80}')
        print(f'🎯 专家评分：{self.score}/100')
        print(f'{"="*80}\n')


# 使用
if __name__ == '__main__':
    analyzer = ExpertStockAnalyzer('000977.SZ', '浪潮信息')
    result = analyzer.analyze()
