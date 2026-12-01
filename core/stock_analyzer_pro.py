#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
童心股票分析系统 - 终极版
包含：六维度分析、新闻情绪、板块对比、智能建议、错误处理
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
import urllib.request
import urllib.parse

# 配置
os.environ['TUSHARE_TOKEN'] = os.getenv('TUSHARE_TOKEN', '')
ts.set_token(os.getenv('TUSHARE_TOKEN'))
pro = ts.pro_api()

# 数据库缓存
DB_PATH = './data/openclaw.db'

class StockAnalyzerPro:
    """
    专业股票分析器
    
    核心思想：
    1. 数据驱动 - 所有判断基于数据，不凭感觉
    2. 多源验证 - Tushare + ClickHouse + RealtimeNews交叉验证
    3. 风险优先 - 先识别风险，再谈收益
    4. 量化评分 - 避免主观判断，用分数说话
    5. 主动验证 - 查股东数、资金流向，验证主力动向
    """
    
    def __init__(self, code, name):
        self.code = code
        self.name = name
        self.data = {
            'performance': {},
            'technical': {},
            'moneyflow': {},
            'valuation': {},
            'holders': {},
            'news': {}
        }
        self.score = 50
        self.risks = []
        self.opportunities = []
        
    def log(self, message):
        """日志记录"""
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        print(f'[{timestamp}] {message}')
        
    def cache_data(self, key, value):
        """缓存数据到SQLite"""
        try:
            conn = sqlite3.connect(DB_PATH)
            cursor = conn.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS analysis_cache (
                    code TEXT,
                    key TEXT,
                    value TEXT,
                    timestamp TEXT,
                    PRIMARY KEY (code, key)
                )
            ''')
            cursor.execute('''
                INSERT OR REPLACE INTO analysis_cache (code, key, value, timestamp)
                VALUES (?, ?, ?, ?)
            ''', (self.code, key, json.dumps(value), datetime.now().isoformat()))
            conn.commit()
            conn.close()
        except:
            pass
    
    def verify_code(self):
        """验证股票代码 - P0级检查"""
        self.log('验证股票代码...')
        try:
            df = pro.stock_basic(ts_code=self.code)
            if df is not None and len(df) > 0:
                actual_name = df.iloc[0]['name']
                industry = df.iloc[0].get('industry', '未知')
                if actual_name != self.name:
                    self.log(f'⚠️ 名称修正：{self.name} -> {actual_name}')
                    self.name = actual_name
                self.data['industry'] = industry
                return True
            else:
                self.log('❌ 股票代码不存在')
                return False
        except Exception as e:
            self.log(f'❌ 验证失败：{str(e)[:50]}')
            return False
    
    def analyze_performance(self):
        """业绩分析 - 权重25%"""
        self.log('分析业绩...')
        try:
            # 最新季度
            df = pro.income(ts_code=self.code, period='20260331')
            if df is not None and len(df) > 0:
                row = df.iloc[0]
                revenue = row.get('total_revenue', 0) / 100000000
                yoy = row.get('revenue_yoy', 0)
                profit = row.get('net_profit', 0) / 100000000
                
                self.data['performance'] = {
                    'revenue': revenue,
                    'yoy': yoy,
                    'profit': profit
                }
                
                # 评分逻辑
                if yoy > 50:
                    self.score += 20
                    self.opportunities.append(f'业绩高增长：{yoy:.1f}%')
                elif yoy > 30:
                    self.score += 15
                elif yoy > 0:
                    self.score += 5
                elif yoy < -20:
                    self.score -= 15
                    self.risks.append(f'业绩大幅下滑：{yoy:.1f}%')
                elif yoy < 0:
                    self.score -= 5
                    self.risks.append(f'业绩下滑：{yoy:.1f}%')
                
                return True
        except Exception as e:
            self.log(f'业绩查询失败：{str(e)[:50]}')
        return False
    
    def analyze_technical(self):
        """技术分析 - 权重25%"""
        self.log('分析技术形态...')
        try:
            df = pro.daily(ts_code=self.code, start_date='20260201', end_date='20260430')
            if df is None or len(df) < 20:
                return False
                
            df = df.sort_values('trade_date', ascending=True)
            
            # 计算指标
            df['ma5'] = df['close'].rolling(5).mean()
            df['ma10'] = df['close'].rolling(10).mean()
            df['ma20'] = df['close'].rolling(20).mean()
            df['ma60'] = df['close'].rolling(60).mean()
            
            latest = df.iloc[-1]
            close = latest['close']
            ma5, ma10, ma20 = df['ma5'].iloc[-1], df['ma10'].iloc[-1], df['ma20'].iloc[-1]
            
            # 趋势判断
            if ma5 > ma10 > ma20:
                trend = '多头排列'
                trend_score = 10
            elif ma5 < ma10 < ma20:
                trend = '空头排列'
                trend_score = -10
                self.risks.append('技术形态弱势（空头排列）')
            else:
                trend = '震荡整理'
                trend_score = 0
            
            # 3个月统计
            start_price = df.iloc[0]['close']
            change_3m = (close - start_price) / start_price * 100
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
                macd_score = 15
                self.opportunities.append('MACD金叉，技术买入信号')
            elif hist.iloc[-1] < 0 and hist.iloc[-2] >= 0:
                macd_signal = '死叉'
                macd_score = -10
                self.risks.append('MACD死叉，技术卖出信号')
            elif hist.iloc[-1] > 0:
                macd_signal = '红柱'
                macd_score = 5
            else:
                macd_signal = '绿柱'
                macd_score = -5
            
            # RSI
            delta = df['close'].diff()
            gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
            loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
            rs = gain / loss
            rsi = 100 - (100 / (1 + rs))
            rsi_val = rsi.iloc[-1]
            
            if rsi_val > 70:
                rsi_status = '超买'
                rsi_score = -5
                self.risks.append(f'RSI超买：{rsi_val:.1f}')
            elif rsi_val < 30:
                rsi_status = '超卖'
                rsi_score = 10
                self.opportunities.append(f'RSI超卖：{rsi_val:.1f}，可能有反弹')
            else:
                rsi_status = '中性'
                rsi_score = 5
            
            self.score += trend_score + macd_score + rsi_score
            
            # 超跌加分
            if change_3m < -20:
                self.score += 10
                self.opportunities.append(f'超跌：{change_3m:.1f}%，反弹空间大')
            elif change_3m > 50:
                self.score -= 10
                self.risks.append(f'涨幅过大：{change_3m:.1f}%，有回调风险')
            
            self.data['technical'] = {
                'close': close,
                'trend': trend,
                'change_3m': change_3m,
                'position': position,
                'macd': macd_signal,
                'rsi': rsi_val,
                'rsi_status': rsi_status,
                'high_3m': high_3m,
                'low_3m': low_3m
            }
            
            return True
            
        except Exception as e:
            self.log(f'技术分析失败：{str(e)[:50]}')
        return False
    
    def analyze_moneyflow(self):
        """资金流向分析 - 权重25%"""
        self.log('分析资金流向...')
        try:
            # 近5日
            df = pro.moneyflow(ts_code=self.code, start_date='20260424', end_date='20260430')
            if df is not None and len(df) > 0:
                net_5d = df['net_mf_amount'].sum()
                
                # 近1月
                df_month = pro.moneyflow(ts_code=self.code, start_date='20260401', end_date='20260430')
                net_month = df_month['net_mf_amount'].sum() if df_month is not None else 0
                
                self.data['moneyflow'] = {
                    'net_5d': net_5d,
                    'net_month': net_month
                }
                
                # 评分
                if net_5d > 100000000:  # 1亿+
                    self.score += 20
                    self.opportunities.append(f'资金大幅流入：{net_5d/10000:.0f}万')
                elif net_5d > 0:
                    self.score += 10
                elif net_5d < -100000000:  # -1亿
                    self.score -= 20
                    self.risks.append(f'资金大幅流出：{net_5d/10000:.0f}万')
                elif net_5d < -50000000:  # -5000万
                    self.score -= 10
                    self.risks.append(f'资金流出：{net_5d/10000:.0f}万')
                
                # 月度验证
                if net_month > 500000000:  # 5亿+
                    self.opportunities.append(f'月度资金大幅流入：{net_month/10000:.0f}万')
                
                return True
        except Exception as e:
            self.log(f'资金流向查询失败：{str(e)[:50]}')
        return False
    
    def analyze_valuation(self):
        """估值分析 - 权重25%"""
        self.log('分析估值...')
        try:
            df = pro.daily_basic(ts_code=self.code, trade_date='20260430')
            if df is not None and len(df) > 0:
                row = df.iloc[0]
                pe = row.get('pe', 0)
                pb = row.get('pb', 0)
                ps = row.get('ps', 0)
                mv = row.get('total_mv', 0) / 10000
                
                self.data['valuation'] = {
                    'pe': pe,
                    'pb': pb,
                    'ps': ps,
                    'mv': mv
                }
                
                # PE评分
                if 0 < pe < 30:
                    self.score += 20
                    self.opportunities.append(f'PE低估：{pe:.1f}')
                elif 30 <= pe < 50:
                    self.score += 15
                elif 50 <= pe < 80:
                    self.score += 5
                elif pe >= 100:
                    self.score -= 20
                    self.risks.append(f'PE过高：{pe:.1f}，估值泡沫')
                elif pe >= 80:
                    self.score -= 10
                    self.risks.append(f'PE偏高：{pe:.1f}')
                
                # 市值评估
                if mv > 1000:
                    self.data['size'] = '大盘股'
                elif mv > 200:
                    self.data['size'] = '中盘股'
                else:
                    self.data['size'] = '小盘股'
                
                return True
        except Exception as e:
            self.log(f'估值查询失败：{str(e)[:50]}')
        return False
    
    def analyze_holders(self):
        """筹码分析（股东户数）- 辅助验证"""
        self.log('分析筹码分布...')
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
                    result['change'] = change
                    result['change_pct'] = change_pct
                    
                    # 筹码分析
                    if change < 0:
                        result['trend'] = '筹码集中（主力吸筹）'
                        self.score += 10
                        self.opportunities.append('筹码集中，主力可能在吸筹')
                    elif change_pct > 10:
                        result['trend'] = '筹码大幅分散（散户接盘）'
                        self.score -= 15
                        self.risks.append(f'筹码大幅分散：+{change_pct:.1f}%，散户接盘')
                    elif change > 0:
                        result['trend'] = '筹码分散'
                        self.score -= 5
                    else:
                        result['trend'] = '筹码稳定'
                
                self.data['holders'] = result
                return True
        except Exception as e:
            self.log(f'筹码分析失败：{str(e)[:50]}')
        return False
    
    def analyze_news(self):
        """新闻情绪分析（RealtimeNews API）"""
        self.log('分析新闻情绪...')
        try:
            # 使用之前保存的news文件或查询API
            import json
            news_file = f'./news_{self.code.split(".")[0]}.json'
            try:
                with open(news_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                
                factors = data.get('factors', {})
                sentiment_1d = factors.get('news_sent_1d', 0)
                sentiment_10d = factors.get('news_sent_10d', 0)
                resonance = factors.get('sector_resonance_30m', 0)
                
                self.data['news'] = {
                    'sentiment_1d': sentiment_1d,
                    'sentiment_10d': sentiment_10d,
                    'resonance': resonance
                }
                
                # 情绪评分
                if sentiment_10d > 0.3:
                    self.score += 10
                    self.opportunities.append(f'新闻情绪正面：{sentiment_10d:.3f}')
                elif sentiment_10d < -0.3:
                    self.score -= 10
                    self.risks.append(f'新闻情绪负面：{sentiment_10d:.3f}')
                
                if resonance > 0.5:
                    self.opportunities.append(f'板块共振强：{resonance:.3f}')
                
                return True
            except:
                pass
        except:
            pass
        return False
    
    def compare_with_peers(self):
        """同行业对比"""
        self.log('同行业对比...')
        try:
            # 根据行业选择对比标的
            industry = self.data.get('industry', '')
            
            # 电源设备对比组
            if '电源' in industry or '电气' in industry:
                peers = [
                    ('002518.SZ', '科士达'),
                    ('002335.SZ', '科华数据'),
                    ('002364.SZ', '中恒电气'),
                    ('000400.SZ', '许继电气')
                ]
            # 服务器对比组
            elif '计算机' in industry or '通信' in industry:
                peers = [
                    ('000977.SZ', '浪潮信息'),
                    ('603019.SH', '中科曙光'),
                    ('000938.SZ', '紫光股份')
                ]
            else:
                return None
            
            results = []
            for peer_code, peer_name in peers:
                try:
                    # PE
                    df = pro.daily_basic(ts_code=peer_code, trade_date='20260430')
                    pe = df.iloc[0]['pe'] if df is not None else 0
                    
                    # 3月涨跌
                    df = pro.daily(ts_code=peer_code, start_date='20260201', end_date='20260430')
                    if df is not None and len(df) > 0:
                        df = df.sort_values('trade_date')
                        change = (df.iloc[-1]['close'] - df.iloc[0]['close']) / df.iloc[0]['close'] * 100
                    else:
                        change = 0
                    
                    # 资金
                    df = pro.moneyflow(ts_code=peer_code, start_date='20260424', end_date='20260430')
                    net = df['net_mf_amount'].sum()/10000 if df is not None else 0
                    
                    results.append({
                        'name': peer_name,
                        'code': peer_code,
                        'pe': pe,
                        'change_3m': change,
                        'net_flow': net,
                        'is_self': peer_code == self.code
                    })
                except:
                    pass
            
            # 排序
            if results:
                results.sort(key=lambda x: x['pe'] if x['pe'] > 0 else 999)
                self.data['peer_comparison'] = results
                return results
                
        except Exception as e:
            self.log(f'对比分析失败：{str(e)[:50]}')
        return None
    
    def generate_strategy(self):
        """生成投资策略"""
        close = self.data['technical'].get('close', 0)
        pe = self.data['valuation'].get('pe', 0)
        
        # 买入区间
        buy_low = close * 0.93  # -7%
        buy_high = close
        
        # 止损（根据波动率）
        stop_loss = close * 0.88  # -12%
        
        # 目标价
        if pe < 30:
            target = close * 1.25  # +25%
        elif pe < 50:
            target = close * 1.18  # +18%
        else:
            target = close * 1.12  # +12%
        
        # 仓位
        if self.score >= 85:
            position = '25-30%'
        elif self.score >= 70:
            position = '20-25%'
        elif self.score >= 55:
            position = '15-20%'
        elif self.score >= 45:
            position = '10-15%（试探）'
        else:
            position = '观望'
        
        return {
            'buy_range': f'{buy_low:.2f}-{buy_high:.2f}',
            'stop_loss': f'{stop_loss:.2f}',
            'target': f'{target:.2f}',
            'position': position,
            'holding_period': '2-3个月',
            'logic': self._generate_logic()
        }
    
    def _generate_logic(self):
        """生成投资逻辑文字"""
        logic = []
        
        if self.opportunities:
            logic.append('优势：' + '；'.join(self.opportunities[:3]))
        if self.risks:
            logic.append('风险：' + '；'.join(self.risks[:3]))
        
        return '。'.join(logic)
    
    def analyze(self, output_format='text'):
        """
        执行完整分析
        
        Args:
            output_format: 'text' 或 'json'
        """
        print(f'\n{"="*80}')
        print(f'【{self.name}（{self.code}）专业分析报告】')
        print(f'{"="*80}')
        print(f'分析时间：{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
        print(f'分析师：童心投资分析系统')
        print(f'{"="*80}')
        
        # 验证
        if not self.verify_code():
            return None
        
        # 六维度分析
        self.analyze_performance()
        self.analyze_technical()
        self.analyze_moneyflow()
        self.analyze_valuation()
        self.analyze_holders()
        self.analyze_news()
        self.compare_with_peers()
        
        # 生成策略
        strategy = self.generate_strategy()
        
        # 输出结果
        self._output_results(strategy)
        
        # 缓存数据
        self.cache_data('full_analysis', {
            'data': self.data,
            'score': self.score,
            'risks': self.risks,
            'opportunities': self.opportunities,
            'strategy': strategy
        })
        
        return {
            'code': self.code,
            'name': self.name,
            'score': self.score,
            'data': self.data,
            'risks': self.risks,
            'opportunities': self.opportunities,
            'strategy': strategy
        }
    
    def _output_results(self, strategy):
        """输出分析结果"""
        # 1. 业绩
        if self.data['performance']:
            p = self.data['performance']
            print(f'\n📊 业绩分析')
            print(f'   Q1营收：{p["revenue"]:.2f}亿元')
            print(f'   同比：{p["yoy"]:.1f}%')
        
        # 2. 技术
        if self.data['technical']:
            t = self.data['technical']
            print(f'\n📈 技术分析')
            print(f'   最新价：{t["close"]:.2f}元')
            print(f'   趋势：{t["trend"]}')
            print(f'   3个月涨跌：{t["change_3m"]:.2f}%')
            print(f'   位置：{t["position"]:.1f}%（从低点到高点）')
            print(f'   MACD：{t["macd"]}')
            print(f'   RSI：{t["rsi"]:.2f}（{t["rsi_status"]}）')
        
        # 3. 资金
        if self.data['moneyflow']:
            m = self.data['moneyflow']
            print(f'\n💰 资金流向')
            print(f'   5日净流入：{m["net_5d"]/10000:+.0f}万元')
            if m.get('net_month'):
                print(f'   月度净流入：{m["net_month"]/10000:+.0f}万元')
        
        # 4. 估值
        if self.data['valuation']:
            v = self.data['valuation']
            print(f'\n💎 估值分析')
            print(f'   PE：{v["pe"]:.2f}')
            print(f'   PB：{v["pb"]:.2f}')
            print(f'   市值：{v["mv"]:.0f}亿元（{self.data.get("size", "未知")}）')
        
        # 5. 筹码
        if self.data['holders']:
            h = self.data['holders']
            print(f'\n🎯 筹码分析')
            print(f'   股东户数：{h["holder_num"]:,}户')
            if 'change' in h:
                print(f'   变化：{h["change"]:+,}户（{h["change_pct"]:+.2f}%）')
                print(f'   趋势：{h.get("trend", "未知")}')
        
        # 6. 新闻
        if self.data['news']:
            n = self.data['news']
            print(f'\n📰 新闻情绪')
            print(f'   10日情绪：{n["sentiment_10d"]:.4f}')
            print(f'   板块共振：{n["resonance"]:.4f}')
        
        # 7. 同行业对比
        if self.data.get('peer_comparison'):
            print(f'\n🏆 同行业对比（按PE排序）')
            print(f'   {"股票":<12} {"PE":<10} {"3月涨跌":<12} {"5日资金":<12}')
            print(f'   {"-"*46}')
            for peer in self.data['peer_comparison'][:5]:
                marker = " << 当前" if peer['is_self'] else ""
                print(f'   {peer["name"]:<10} {peer["pe"]:>8.2f} {peer["change_3m"]:>10.2f}% {peer["net_flow"]:>10.0f}万{marker}')
        
        # 8. 风险与机会
        print(f'\n⚠️ 风险提示')
        for risk in self.risks[:5]:
            print(f'   • {risk}')
        
        if not self.risks:
            print(f'   • 未发现重大风险')
        
        print(f'\n✅ 投资机会')
        for opp in self.opportunities[:5]:
            print(f'   • {opp}')
        
        if not self.opportunities:
            print(f'   • 未发现明显机会')
        
        # 9. 综合评分
        print(f'\n{"="*80}')
        print(f'🎯 综合评分：{self.score}/100')
        
        if self.score >= 85:
            rating = '⭐⭐⭐ 强烈推荐'
        elif self.score >= 70:
            rating = '⭐⭐ 推荐'
        elif self.score >= 55:
            rating = '⭐ 中性偏积极'
        elif self.score >= 45:
            rating = '⚪ 中性'
        else:
            rating = '❌ 回避'
        
        print(f'📋 投资评级：{rating}')
        print(f'{"="*80}')
        
        # 10. 投资策略
        print(f'\n💡 投资策略')
        print(f'   买入区间：{strategy["buy_range"]}元')
        print(f'   止损位：{strategy["stop_loss"]}元（-12%）')
        print(f'   目标位：{strategy["target"]}元')
        print(f'   建议仓位：{strategy["position"]}')
        print(f'   持有周期：{strategy["holding_period"]}')
        print(f'\n   投资逻辑：{strategy["logic"]}')
        
        print(f'\n{"="*80}')
        print(f'免责声明：本分析仅供参考，不构成投资建议。投资有风险，入市需谨慎。')
        print(f'{"="*80}\n')


def batch_analyze(stocks, sort_by='score'):
    """
    批量分析多只股票
    
    Args:
        stocks: [(code, name), ...]
        sort_by: 'score', 'pe', 'change_3m'
    """
    results = []
    
    print(f'\n{"="*80}')
    print(f'【批量分析 - 共{len(stocks)}只股票】')
    print(f'{"="*80}\n')
    
    for i, (code, name) in enumerate(stocks, 1):
        print(f'\n分析进度：{i}/{len(stocks)}')
        analyzer = StockAnalyzerPro(code, name)
        result = analyzer.analyze()
        if result:
            results.append(result)
    
    # 排序
    if sort_by == 'score':
        results.sort(key=lambda x: x['score'], reverse=True)
    elif sort_by == 'pe':
        results.sort(key=lambda x: x['data']['valuation'].get('pe', 999))
    elif sort_by == 'change_3m':
        results.sort(key=lambda x: x['data']['technical'].get('change_3m', 0), reverse=True)
    
    # 输出排名
    print(f'\n{"="*80}')
    print('【分析结果排名】')
    print(f'{"="*80}')
    print(f'{"排名":<6} {"股票":<12} {"评分":<8} {"评级":<12} {"PE":<8} {"3月涨跌":<10} {"资金(万)":<12}')
    print(f'{"-"*80}')
    
    for i, r in enumerate(results, 1):
        score = r['score']
        pe = r['data']['valuation'].get('pe', 0)
        change = r['data']['technical'].get('change_3m', 0)
        net = r['data']['moneyflow'].get('net_5d', 0) / 10000
        
        if score >= 85:
            rating = '强烈推荐'
        elif score >= 70:
            rating = '推荐'
        elif score >= 55:
            rating = '中性偏积极'
        elif score >= 45:
            rating = '中性'
        else:
            rating = '回避'
        
        print(f'{i:<6} {r["name"]:<10} {score:>6}分   {rating:<10} {pe:>7.1f} {change:>9.1f}% {net:>11.0f}')
    
    print(f'{"="*80}\n')
    
    return results


# ============ 使用示例 ============
if __name__ == '__main__':
    # 单只股票分析
    analyzer = StockAnalyzerPro('000977.SZ', '浪潮信息')
    result = analyzer.analyze()
    
    # 批量分析（取消注释使用）
    # stocks = [
    #     ('000977.SZ', '浪潮信息'),
    #     ('002518.SZ', '科士达'),
    #     ('603019.SH', '中科曙光'),
    #     ('002335.SZ', '科华数据'),
    # ]
    # batch_analyze(stocks, sort_by='score')
