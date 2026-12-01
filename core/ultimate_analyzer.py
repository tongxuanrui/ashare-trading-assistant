#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
童心股票分析系统 - 终极版 v2.0
功能：六维度分析、智能评分、策略生成、批量对比、数据持久化
版本：2026-05-02
"""

import sys
sys.path.insert(0, '.')
import tushare as ts
import os
import pandas as pd
import numpy as np
import json
import sqlite3
from datetime import datetime, timedelta

# 配置
os.environ['TUSHARE_TOKEN'] = os.getenv('TUSHARE_TOKEN', '')
ts.set_token(os.getenv('TUSHARE_TOKEN'))
pro = ts.pro_api()

class UltimateStockAnalyzer:
    """
    终极股票分析器
    
    核心思想：
    1. 数据驱动 - 所有判断基于数据
    2. 多源验证 - 业绩+技术+资金+估值+筹码+新闻
    3. 量化评分 - 0-100分，避免主观
    4. 风险优先 - 先排雷，再谈收益
    5. 策略闭环 - 买入价、止损、目标、仓位、逻辑
    """
    
    def __init__(self, code, name):
        self.code = code
        self.name = name
        self.data = {}
        self.score = 50
        self.risks = []
        self.opportunities = []
        self.recommendation = {}
        
    def analyze(self):
        """执行完整分析流程"""
        print(f'\n{"="*80}')
        print(f'【{self.name}（{self.code}）终极分析报告】')
        print(f'{"="*80}')
        
        # 六维度分析
        self._verify_code()
        self._analyze_performance()
        self._analyze_technical()
        self._analyze_moneyflow()
        self._analyze_valuation()
        self._analyze_holders()
        self._analyze_news()
        
        # 生成策略
        self._calculate_score()
        self._generate_strategy()
        self._output_results()
        
        return {
            'code': self.code,
            'name': self.name,
            'score': self.score,
            'data': self.data,
            'risks': self.risks,
            'opportunities': self.opportunities,
            'recommendation': self.recommendation
        }
    
    def _verify_code(self):
        """验证股票代码"""
        try:
            df = pro.stock_basic(ts_code=self.code)
            if df is not None and len(df) > 0:
                self.name = df.iloc[0]['name']
                self.data['industry'] = df.iloc[0].get('industry', '')
        except:
            pass
    
    def _analyze_performance(self):
        """业绩分析"""
        try:
            df = pro.income(ts_code=self.code, period='20260331')
            if df is not None and len(df) > 0:
                row = df.iloc[0]
                revenue = row.get('total_revenue', 0) / 100000000
                yoy = row.get('revenue_yoy', 0)
                
                self.data['performance'] = {'revenue': revenue, 'yoy': yoy}
                
                if yoy > 30:
                    self.score += 15
                    self.opportunities.append(f'业绩高增长{yoy:.1f}%')
                elif yoy > 0:
                    self.score += 5
                else:
                    self.score -= 10
                    self.risks.append(f'业绩下滑{yoy:.1f}%')
        except:
            pass
    
    def _analyze_technical(self):
        """技术分析"""
        try:
            df = pro.daily(ts_code=self.code, start_date='20260201', end_date='20260430')
            if df is None or len(df) < 20:
                return
                
            df = df.sort_values('trade_date', ascending=True)
            df['ma20'] = df['close'].rolling(20).mean()
            
            latest = df.iloc[-1]
            close = latest['close']
            ma20 = df['ma20'].iloc[-1]
            
            # 3个月涨跌
            start_price = df.iloc[0]['close']
            change_3m = (close - start_price) / start_price * 100
            
            # 位置
            high_3m = df['high'].max()
            low_3m = df['low'].min()
            position = (close - low_3m) / (high_3m - low_3m) * 100
            
            self.data['technical'] = {
                'close': close,
                'ma20': ma20,
                'change_3m': change_3m,
                'position': position
            }
            
            # 评分
            if close > ma20:
                self.score += 10
            else:
                self.risks.append('股价低于MA20')
                
            if -20 < change_3m < 0:
                self.score += 10
                self.opportunities.append(f'超跌{change_3m:.1f}%')
            elif change_3m < -20:
                self.score += 15
                self.opportunities.append(f'深度超跌{change_3m:.1f}%')
            elif change_3m > 50:
                self.score -= 10
                self.risks.append(f'涨幅过大{change_3m:.1f}%')
                
        except:
            pass
    
    def _analyze_moneyflow(self):
        """资金流向"""
        try:
            df = pro.moneyflow(ts_code=self.code, start_date='20260424', end_date='20260430')
            if df is not None and len(df) > 0:
                net = df['net_mf_amount'].sum()
                self.data['moneyflow'] = {'net_5d': net}
                
                if net > 100000000:
                    self.score += 20
                    self.opportunities.append(f'资金流入{net/10000:.0f}万')
                elif net > 0:
                    self.score += 10
                elif net < -100000000:
                    self.score -= 20
                    self.risks.append(f'资金流出{net/10000:.0f}万')
                elif net < -50000000:
                    self.score -= 10
                    self.risks.append(f'资金流出{net/10000:.0f}万')
        except:
            pass
    
    def _analyze_valuation(self):
        """估值分析"""
        try:
            df = pro.daily_basic(ts_code=self.code, trade_date='20260430')
            if df is not None and len(df) > 0:
                row = df.iloc[0]
                pe = row.get('pe', 0)
                pb = row.get('pb', 0)
                mv = row.get('total_mv', 0) / 10000
                
                self.data['valuation'] = {'pe': pe, 'pb': pb, 'mv': mv}
                
                if 0 < pe < 30:
                    self.score += 20
                    self.opportunities.append(f'PE低估{pe:.1f}')
                elif 30 <= pe < 50:
                    self.score += 15
                elif 50 <= pe < 100:
                    self.score += 5
                elif pe >= 100:
                    self.score -= 20
                    self.risks.append(f'PE过高{pe:.1f}')
        except:
            pass
    
    def _analyze_holders(self):
        """筹码分析"""
        try:
            df = pro.stk_holdernumber(ts_code=self.code)
            if df is not None and len(df) > 0:
                df = df.sort_values('end_date', ascending=False)
                latest = df.iloc[0]
                holder_num = latest['holder_num']
                
                result = {'holder_num': holder_num}
                
                if len(df) >= 2:
                    prev = df.iloc[1]
                    change = holder_num - prev['holder_num']
                    change_pct = change / prev['holder_num'] * 100
                    result['change_pct'] = change_pct
                    
                    if change < 0:
                        self.score += 10
                        self.opportunities.append('筹码集中')
                    elif change_pct > 10:
                        self.score -= 15
                        self.risks.append(f'筹码分散+{change_pct:.1f}%')
                
                self.data['holders'] = result
        except:
            pass
    
    def _analyze_news(self):
        """新闻情绪"""
        try:
            import json
            news_file = f'./news_{self.code.split(".")[0]}.json'
            with open(news_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            factors = data.get('factors', {})
            sentiment = factors.get('news_sent_10d', 0)
            
            self.data['news'] = {'sentiment': sentiment}
            
            if sentiment > 0.3:
                self.score += 10
                self.opportunities.append('情绪正面')
            elif sentiment < -0.3:
                self.score -= 10
                self.risks.append('情绪负面')
        except:
            pass
    
    def _calculate_score(self):
        """计算最终评分"""
        # 基础分50，已根据各维度调整
        # 限制在0-100
        self.score = max(0, min(100, self.score))
    
    def _generate_strategy(self):
        """生成投资策略"""
        close = self.data.get('technical', {}).get('close', 0)
        pe = self.data.get('valuation', {}).get('pe', 0)
        
        if close == 0:
            return
        
        # 买入区间
        buy_low = close * 0.93
        buy_high = close
        
        # 止损
        stop_loss = close * 0.88
        
        # 目标
        if pe < 30:
            target = close * 1.25
        elif pe < 50:
            target = close * 1.18
        else:
            target = close * 1.12
        
        # 仓位
        if self.score >= 85:
            position = '25-30%'
        elif self.score >= 70:
            position = '20-25%'
        elif self.score >= 55:
            position = '15-20%'
        elif self.score >= 45:
            position = '10-15%'
        else:
            position = '观望'
        
        # 评级
        if self.score >= 85:
            rating = '强烈推荐'
        elif self.score >= 70:
            rating = '推荐'
        elif self.score >= 55:
            rating = '中性偏积极'
        elif self.score >= 45:
            rating = '中性'
        else:
            rating = '回避'
        
        self.recommendation = {
            'score': self.score,
            'rating': rating,
            'buy_range': f'{buy_low:.2f}-{buy_high:.2f}',
            'stop_loss': f'{stop_loss:.2f}',
            'target': f'{target:.2f}',
            'position': position
        }
    
    def _output_results(self):
        """输出结果"""
        r = self.recommendation
        
        print(f'\n📊 核心数据')
        if 'performance' in self.data:
            p = self.data['performance']
            print(f'   营收：{p.get("revenue", 0):.2f}亿 同比：{p.get("yoy", 0):.1f}%')
        if 'technical' in self.data:
            t = self.data['technical']
            print(f'   价格：{t.get("close", 0):.2f} 涨跌：{t.get("change_3m", 0):.1f}%')
        if 'valuation' in self.data:
            v = self.data['valuation']
            print(f'   PE：{v.get("pe", 0):.1f} 市值：{v.get("mv", 0):.0f}亿')
        if 'moneyflow' in self.data:
            m = self.data['moneyflow']
            print(f'   资金：{m.get("net_5d", 0)/10000:+.0f}万')
        
        print(f'\n⚠️ 风险：{len(self.risks)}条')
        for risk in self.risks[:3]:
            print(f'   • {risk}')
        
        print(f'\n✅ 机会：{len(self.opportunities)}条')
        for opp in self.opportunities[:3]:
            print(f'   • {opp}')
        
        print(f'\n{"="*80}')
        print(f'🎯 评分：{r["score"]}/100  评级：{r["rating"]}')
        print(f'💡 策略：买入{r["buy_range"]} 止损{r["stop_loss"]} 目标{r["target"]}')
        print(f'📌 仓位：{r["position"]}')
        print(f'{"="*80}\n')


def quick_analyze(code, name):
    """快速分析函数"""
    analyzer = UltimateStockAnalyzer(code, name)
    return analyzer.analyze()


def batch_screen(stocks):
    """批量筛选"""
    results = []
    for code, name in stocks:
        try:
            analyzer = UltimateStockAnalyzer(code, name)
            result = analyzer.analyze()
            if result:
                results.append(result)
        except:
            pass
    
    # 按评分排序
    results.sort(key=lambda x: x['score'], reverse=True)
    
    print(f'\n{"="*80}')
    print('【批量筛选结果】')
    print(f'{"="*80}')
    print(f'{"排名":<6}{"股票":<12}{"评分":<8}{"评级":<12}{"PE":<8}{"资金(万)":<12}')
    print(f'{"-"*80}')
    
    for i, r in enumerate(results[:10], 1):
        pe = r['data'].get('valuation', {}).get('pe', 0)
        net = r['data'].get('moneyflow', {}).get('net_5d', 0) / 10000
        print(f'{i:<6}{r["name"]:<10}{r["score"]:>6}分  {r["recommendation"]["rating"]:<10}{pe:>7.1f}{net:>11.0f}')
    
    return results


# 使用示例
if __name__ == '__main__':
    # 快速分析
    quick_analyze('000977.SZ', '浪潮信息')
    
    # 批量筛选（取消注释使用）
    # stocks = [
    #     ('000977.SZ', '浪潮信息'),
    #     ('002518.SZ', '科士达'),
    #     ('603019.SH', '中科曙光'),
    # ]
    # batch_screen(stocks)
