#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
股票深度分析系统 - 童心投资分析框架
包含：业绩、技术、资金、估值、筹码、新闻六维度分析
作者：童心
版本：2026-05-02
"""

import sys
sys.path.insert(0, '.')
import tushare as ts
import os
import pandas as pd
import numpy as np
from datetime import datetime, timedelta

# 配置
os.environ['TUSHARE_TOKEN'] = os.getenv('TUSHARE_TOKEN', '')
ts.set_token(os.getenv('TUSHARE_TOKEN'))
pro = ts.pro_api()

class StockAnalyzer:
    """股票深度分析器"""
    
    def __init__(self, code, name):
        self.code = code
        self.name = name
        self.data = {}
        self.score = 50  # 基础分
        self.recommendation = {}
        
    def verify_code(self):
        """1. 验证股票代码"""
        try:
            df = pro.stock_basic(ts_code=self.code)
            if df is not None and len(df) > 0:
                actual_name = df.iloc[0]['name']
                if actual_name != self.name:
                    print(f"⚠️  名称不匹配！代码{self.code}对应{actual_name}，不是{self.name}")
                    self.name = actual_name
                return True
            return False
        except:
            return False
    
    def analyze_performance(self):
        """2. 业绩分析"""
        try:
            df = pro.income(ts_code=self.code, period='20260331')
            if df is not None and len(df) > 0:
                row = df.iloc[0]
                revenue = row.get('total_revenue', 0) / 100000000
                yoy = row.get('revenue_yoy', 0)
                profit = row.get('net_profit', 0) / 100000000
                
                self.data['revenue'] = revenue
                self.data['revenue_yoy'] = yoy
                self.data['profit'] = profit
                
                # 评分
                if yoy > 30:
                    self.score += 15
                elif yoy > 0:
                    self.score += 5
                elif yoy < -20:
                    self.score -= 10
                    
                return {
                    'revenue': revenue,
                    'yoy': yoy,
                    'profit': profit
                }
        except:
            pass
        return None
    
    def analyze_technical(self):
        """3. 技术分析"""
        try:
            df = pro.daily(ts_code=self.code, start_date='20260201', end_date='20260430')
            if df is not None and len(df) >= 20:
                df = df.sort_values('trade_date', ascending=True)
                
                # 均线
                df['ma5'] = df['close'].rolling(5).mean()
                df['ma10'] = df['close'].rolling(10).mean()
                df['ma20'] = df['close'].rolling(20).mean()
                
                latest = df.iloc[-1]
                close = latest['close']
                ma5, ma10, ma20 = df['ma5'].iloc[-1], df['ma10'].iloc[-1], df['ma20'].iloc[-1]
                
                # 趋势判断
                if ma5 > ma10 > ma20:
                    trend = '多头排列'
                    self.score += 10
                elif ma5 < ma10 < ma20:
                    trend = '空头排列'
                    self.score -= 5
                else:
                    trend = '震荡'
                
                # 3个月涨跌
                start_price = df.iloc[0]['close']
                change_3m = (close - start_price) / start_price * 100
                
                # 位置
                high_3m = df['high'].max()
                low_3m = df['low'].min()
                position = (close - low_3m) / (high_3m - low_3m) * 100
                
                # MACD
                exp1 = df['close'].ewm(span=12, adjust=False).mean()
                exp2 = df['close'].ewm(span=26, adjust=False).mean()
                macd = exp1 - exp2
                signal = macd.ewm(span=9, adjust=False).mean()
                hist = macd - signal
                
                if hist.iloc[-1] > 0 and hist.iloc[-2] <= 0:
                    macd_signal = '金叉'
                    self.score += 10
                elif hist.iloc[-1] < 0:
                    macd_signal = '绿柱'
                else:
                    macd_signal = '红柱'
                    self.score += 5
                
                # RSI
                delta = df['close'].diff()
                gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
                loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
                rs = gain / loss
                rsi = 100 - (100 / (1 + rs))
                rsi_val = rsi.iloc[-1]
                
                if 30 < rsi_val < 70:
                    self.score += 5
                
                self.data['close'] = close
                self.data['change_3m'] = change_3m
                self.data['position'] = position
                
                return {
                    'close': close,
                    'trend': trend,
                    'change_3m': change_3m,
                    'position': position,
                    'macd': macd_signal,
                    'rsi': rsi_val
                }
        except:
            pass
        return None
    
    def analyze_moneyflow(self):
        """4. 资金流向分析"""
        try:
            df = pro.moneyflow(ts_code=self.code, start_date='20260424', end_date='20260430')
            if df is not None and len(df) > 0:
                net = df['net_mf_amount'].sum()
                self.data['net_flow'] = net
                
                if net > 100000000:  # 流入1亿+
                    self.score += 15
                elif net > 0:
                    self.score += 10
                elif net < -50000000:  # 流出5000万+
                    self.score -= 10
                
                return {'net_flow': net}
        except:
            pass
        return None
    
    def analyze_valuation(self):
        """5. 估值分析"""
        try:
            df = pro.daily_basic(ts_code=self.code, trade_date='20260430')
            if df is not None and len(df) > 0:
                row = df.iloc[0]
                pe = row.get('pe', 0)
                pb = row.get('pb', 0)
                mv = row.get('total_mv', 0) / 10000
                
                self.data['pe'] = pe
                self.data['pb'] = pb
                self.data['mv'] = mv
                
                # PE评分
                if 0 < pe < 30:
                    self.score += 20
                elif 30 <= pe < 50:
                    self.score += 15
                elif 50 <= pe < 100:
                    self.score += 5
                elif pe >= 100:
                    self.score -= 15
                
                return {'pe': pe, 'pb': pb, 'mv': mv}
        except:
            pass
        return None
    
    def analyze_holders(self):
        """6. 股东户数分析（筹码）"""
        try:
            df = pro.stk_holdernumber(ts_code=self.code)
            if df is not None and len(df) > 0:
                df = df.sort_values('end_date', ascending=False)
                latest = df.iloc[0]
                holder_num = latest['holder_num']
                
                if len(df) >= 2:
                    prev = df.iloc[1]
                    change = holder_num - prev['holder_num']
                    change_pct = change / prev['holder_num'] * 100
                    
                    # 股东数减少=筹码集中=加分
                    if change < 0:
                        self.score += 10
                    elif change_pct > 10:  # 大幅增加
                        self.score -= 10
                    
                    return {
                        'holder_num': holder_num,
                        'change': change,
                        'change_pct': change_pct
                    }
                
                return {'holder_num': holder_num}
        except:
            pass
        return None
    
    def generate_recommendation(self):
        """生成投资建议"""
        close = self.data.get('close', 0)
        pe = self.data.get('pe', 0)
        
        # 买入价（当前价-5%到当前价）
        buy_price_low = close * 0.95
        buy_price_high = close
        
        # 止损价（-10%）
        stop_loss = close * 0.90
        
        # 目标价（+15%到+20%）
        target = close * 1.15
        
        # 仓位
        if self.score >= 80:
            position = '20-25%'
        elif self.score >= 65:
            position = '15-20%'
        elif self.score >= 50:
            position = '10-15%'
        else:
            position = '观望'
        
        return {
            'buy_range': f'{buy_price_low:.2f}-{buy_price_high:.2f}',
            'stop_loss': f'{stop_loss:.2f}',
            'target': f'{target:.2f}',
            'position': position
        }
    
    def analyze(self):
        """执行完整分析"""
        print(f'\n{"="*70}')
        print(f'【{self.name}（{self.code}）深度分析报告】')
        print(f'{"="*70}')
        print(f'分析时间：{datetime.now().strftime("%Y-%m-%d %H:%M")}')
        
        # 验证代码
        if not self.verify_code():
            print('❌ 股票代码验证失败')
            return
        
        # 六维度分析
        performance = self.analyze_performance()
        technical = self.analyze_technical()
        moneyflow = self.analyze_moneyflow()
        valuation = self.analyze_valuation()
        holders = self.analyze_holders()
        
        # 输出结果
        print(f'\n1. 业绩分析')
        if performance:
            print(f'   Q1营收：{performance["revenue"]:.2f}亿')
            print(f'   同比：{performance["yoy"]:.1f}%')
        
        print(f'\n2. 技术分析')
        if technical:
            print(f'   最新价：{technical["close"]:.2f}')
            print(f'   趋势：{technical["trend"]}')
            print(f'   3个月涨跌：{technical["change_3m"]:.2f}%')
            print(f'   当前位置：{technical["position"]:.1f}%')
            print(f'   MACD：{technical["macd"]}')
            print(f'   RSI：{technical["rsi"]:.2f}')
        
        print(f'\n3. 资金流向')
        if moneyflow:
            print(f'   5日净流入：{moneyflow["net_flow"]/10000:.0f}万元')
        
        print(f'\n4. 估值分析')
        if valuation:
            print(f'   PE：{valuation["pe"]:.2f}')
            print(f'   PB：{valuation["pb"]:.2f}')
            print(f'   市值：{valuation["mv"]:.0f}亿')
        
        print(f'\n5. 筹码分析')
        if holders:
            print(f'   股东户数：{holders["holder_num"]:,}户')
            if 'change' in holders:
                print(f'   环比变化：{holders["change"]:+,}户（{holders["change_pct"]:+.2f}%）')
        
        # 评分
        print(f'\n6. 综合评分')
        print(f'   评分：{self.score}/100')
        if self.score >= 80:
            rating = '强烈推荐'
        elif self.score >= 65:
            rating = '推荐'
        elif self.score >= 50:
            rating = '中性'
        else:
            rating = '回避'
        print(f'   评级：{rating}')
        
        # 投资建议
        rec = self.generate_recommendation()
        print(f'\n7. 投资建议')
        print(f'   买入区间：{rec["buy_range"]}元')
        print(f'   止损位：{rec["stop_loss"]}元')
        print(f'   目标位：{rec["target"]}元')
        print(f'   建议仓位：{rec["position"]}')
        
        print(f'\n{"="*70}')
        
        return {
            'score': self.score,
            'rating': rating,
            'recommendation': rec,
            'data': self.data
        }


def batch_analyze(stocks):
    """批量分析多只股票"""
    results = []
    for code, name in stocks:
        analyzer = StockAnalyzer(code, name)
        result = analyzer.analyze()
        if result:
            results.append((name, result))
    
    # 排序输出
    print(f'\n{"="*70}')
    print('【批量分析结果排名】')
    print(f'{"="*70}')
    results.sort(key=lambda x: x[1]['score'], reverse=True)
    
    for i, (name, result) in enumerate(results, 1):
        print(f'{i}. {name}：{result["score"]}分 - {result["rating"]}')
    
    return results


# ============ 使用示例 ============
if __name__ == '__main__':
    # 单只股票分析
    analyzer = StockAnalyzer('000977.SZ', '浪潮信息')
    result = analyzer.analyze()
    
    # 批量分析（取消注释使用）
    # stocks = [
    #     ('000977.SZ', '浪潮信息'),
    #     ('002518.SZ', '科士达'),
    #     ('603019.SH', '中科曙光'),
    # ]
    # batch_analyze(stocks)
