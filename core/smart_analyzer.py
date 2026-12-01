#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
童心股票分析系统 - 终极版 v2.1（补充版）
新增：动态权重、板块判断、人工验证提示
"""

import sys
sys.path.insert(0, '.')
import tushare as ts
import os
import pandas as pd
import numpy as np
import json
from datetime import datetime

os.environ['TUSHARE_TOKEN'] = os.getenv('TUSHARE_TOKEN', '')
ts.set_token(os.getenv('TUSHARE_TOKEN'))
pro = ts.pro_api()

class SmartStockAnalyzer:
    """
    智能股票分析器（系统+人工结合版）
    
    使用流程：
    1. 系统快速分析（5分钟）
    2. 人工深度验证（15分钟）
    3. 结合大盘环境调整
    4. 最终决策
    """
    
    def __init__(self, code, name, market_status='neutral'):
        """
        Args:
            code: 股票代码
            name: 股票名称
            market_status: 'bull'(牛市)/'bear'(熊市)/'neutral'(震荡)
        """
        self.code = code
        self.name = name
        self.market_status = market_status
        self.data = {}
        self.score = 50
        self.risks = []
        self.opportunities = []
        self.weights = self._set_weights()
        
    def _set_weights(self):
        """根据市场环境设置权重"""
        weights = {
            'bull': {'performance': 30, 'technical': 20, 'moneyflow': 30, 'valuation': 20},
            'bear': {'performance': 20, 'technical': 30, 'moneyflow': 20, 'valuation': 30},
            'neutral': {'performance': 25, 'technical': 25, 'moneyflow': 25, 'valuation': 25}
        }
        return weights.get(self.market_status, weights['neutral'])
    
    def analyze(self):
        """执行分析"""
        print(f'\n{"="*80}')
        print(f'【{self.name}（{self.code}）智能分析报告】')
        print(f'市场环境：{self.market_status} | 权重：{self.weights}')
        print(f'{"="*80}')
        
        # 系统分析
        self._verify_code()
        self._analyze_performance()
        self._analyze_technical()
        self._analyze_moneyflow()
        self._analyze_valuation()
        self._analyze_holders()
        
        # 计算评分
        self._calculate_score()
        
        # 输出结果 + 人工验证提示
        self._output_results()
        self._print_manual_checks()
        
        return {
            'code': self.code,
            'name': self.name,
            'score': self.score,
            'data': self.data,
            'risks': self.risks,
            'opportunities': self.opportunities,
            'weights': self.weights
        }
    
    def _verify_code(self):
        """验证代码"""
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
                
                # 根据市场环境调整评分
                weight = self.weights['performance'] / 25  # 标准化
                if yoy > 30:
                    self.score += 15 * weight
                    self.opportunities.append(f'业绩高增长{yoy:.1f}%')
                elif yoy > 0:
                    self.score += 5 * weight
                else:
                    self.score -= 10 * weight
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
            
            start_price = df.iloc[0]['close']
            change_3m = (close - start_price) / start_price * 100
            
            self.data['technical'] = {
                'close': close,
                'ma20': ma20,
                'change_3m': change_3m
            }
            
            weight = self.weights['technical'] / 25
            
            if close > ma20:
                self.score += 10 * weight
            else:
                self.risks.append('股价低于MA20')
                
            if -20 < change_3m < 0:
                self.score += 10 * weight
                self.opportunities.append(f'超跌{change_3m:.1f}%')
            elif change_3m < -20:
                self.score += 15 * weight
                self.opportunities.append(f'深度超跌{change_3m:.1f}%')
        except:
            pass
    
    def _analyze_moneyflow(self):
        """资金流向"""
        try:
            df = pro.moneyflow(ts_code=self.code, start_date='20260424', end_date='20260430')
            if df is not None and len(df) > 0:
                net = df['net_mf_amount'].sum()
                self.data['moneyflow'] = {'net_5d': net}
                
                weight = self.weights['moneyflow'] / 25
                
                if net > 100000000:
                    self.score += 20 * weight
                    self.opportunities.append(f'资金流入{net/10000:.0f}万')
                elif net > 0:
                    self.score += 10 * weight
                elif net < -100000000:
                    self.score -= 20 * weight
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
                
                self.data['valuation'] = {'pe': pe}
                
                weight = self.weights['valuation'] / 25
                
                if 0 < pe < 30:
                    self.score += 20 * weight
                    self.opportunities.append(f'PE低估{pe:.1f}')
                elif 30 <= pe < 50:
                    self.score += 15 * weight
                elif pe >= 100:
                    self.score -= 20 * weight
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
                
                if len(df) >= 2:
                    prev = df.iloc[1]
                    change_pct = (holder_num - prev['holder_num']) / prev['holder_num'] * 100
                    
                    if change_pct < 0:
                        self.score += 10
                        self.opportunities.append('筹码集中')
                    elif change_pct > 10:
                        self.score -= 15
                        self.risks.append(f'筹码分散+{change_pct:.1f}%')
        except:
            pass
    
    def _calculate_score(self):
        """计算最终评分"""
        self.score = max(0, min(100, int(self.score)))
    
    def _output_results(self):
        """输出结果"""
        print(f'\n📊 系统分析结果')
        print(f'   评分：{self.score}/100')
        
        if self.score >= 80:
            rating = '⭐⭐⭐ 强烈推荐'
        elif self.score >= 65:
            rating = '⭐⭐ 推荐'
        elif self.score >= 50:
            rating = '⭐ 中性'
        else:
            rating = '❌ 回避'
        print(f'   评级：{rating}')
        
        print(f'\n⚠️ 系统识别的风险（{len(self.risks)}条）：')
        for risk in self.risks[:5]:
            print(f'   • {risk}')
        
        print(f'\n✅ 系统识别的机会（{len(self.opportunities)}条）：')
        for opp in self.opportunities[:5]:
            print(f'   • {opp}')
    
    def _print_manual_checks(self):
        """输出人工验证清单"""
        print(f'\n{"="*80}')
        print('【⚠️  人工验证清单 - 必须手动检查】')
        print(f'{"="*80}')
        
        checks = [
            '□ 1. 大盘环境：当前是牛市/熊市/震荡？（系统假设为' + self.market_status + '）',
            '□ 2. 板块轮动：' + self.data.get('industry', '该行业') + '是否是当前热点？',
            '□ 3. 新闻验证：最近7天是否有重大利好/利空新闻？',
            '□ 4. 龙虎榜：最近是否有机构大额买入/卖出？',
            '□ 5. 业绩验证：Q1业绩是否真实增长，还是财务调节？',
            '□ 6. 估值对比：和同行业比，PE是否真的便宜？',
            '□ 7. 技术确认：日线/周线/月线是否都支持买入？',
            '□ 8. 资金流向：盘中资金是否持续流入，还是尾盘偷袭？',
            '□ 9. 仓位控制：当前总仓位多少？是否符合20-30%原则？',
            '□ 10. 止损准备：如果跌-8%，能否坚决止损？'
        ]
        
        for check in checks:
            print(f'   {check}')
        
        print(f'\n💡 使用建议：')
        print(f'   1. 系统评分≥70分 + 人工验证通过 = 可以买入')
        print(f'   2. 系统评分50-70分 + 人工发现亮点 = 小仓位试探')
        print(f'   3. 系统评分<50分 = 直接放弃，不人工验证')
        print(f'   4. 任何情况下，单股仓位不超过20%，总仓位不超过50%')
        
        print(f'\n{"="*80}')


# 使用示例
def analyze_with_system(code, name, market='neutral'):
    """
    使用系统分析 + 人工验证
    
    Args:
        code: 股票代码
        name: 股票名称
        market: 市场环境 'bull'/'bear'/'neutral'
    """
    print(f'\n{"="*80}')
    print(f'开始分析：{name}（{code}）')
    print(f'市场环境：{market}')
    print(f'{"="*80}')
    
    # 系统分析（5分钟）
    analyzer = SmartStockAnalyzer(code, name, market)
    result = analyzer.analyze()
    
    # 人工验证（15分钟）- 这里需要用户自己完成
    print(f'\n⏸️  系统分析完成，请完成人工验证清单后再做决策！')
    
    return result


if __name__ == '__main__':
    # 示例：分析浪潮信息
    analyze_with_system('000977.SZ', '浪潮信息', 'neutral')
