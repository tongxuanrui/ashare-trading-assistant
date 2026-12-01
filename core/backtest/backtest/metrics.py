"""
绩效分析模块

职责：
1. 计算收益率、风险指标
2. 与基准对比
3. 交易分析
4. 生成回测报告
"""

import pandas as pd
import numpy as np
from typing import Dict, List
from datetime import datetime


class PerformanceMetrics:
    """绩效指标计算"""
    
    def calculate(self, daily_nav: pd.DataFrame, trades: List[Dict], 
                  benchmark_df: pd.DataFrame, initial_capital: float) -> Dict:
        """
        计算完整绩效指标
        
        Args:
            daily_nav: 每日净值 DataFrame (columns: trade_date, nav, total_value)
            trades: 交易记录列表
            benchmark_df: 基准数据 DataFrame
            initial_capital: 初始资金
        """
        if daily_nav.empty:
            return self._empty_metrics()
            
        metrics = {}
        
        # 1. 收益指标
        metrics.update(self._calc_return_metrics(daily_nav, initial_capital))
        
        # 2. 风险指标
        metrics.update(self._calc_risk_metrics(daily_nav))
        
        # 3. 与基准对比
        if not benchmark_df.empty:
            metrics.update(self._calc_benchmark_metrics(daily_nav, benchmark_df))
        
        # 4. 交易指标
        metrics.update(self._calc_trade_metrics(trades))
        
        return metrics
    
    def _empty_metrics(self) -> Dict:
        """空指标"""
        return {
            'total_return': 0.0,
            'annual_return': 0.0,
            'max_drawdown': 0.0,
            'volatility': 0.0,
            'sharpe_ratio': 0.0,
            'total_trades': 0,
            'win_rate': 0.0,
        }
    
    def _calc_return_metrics(self, daily_nav: pd.DataFrame, initial_capital: float) -> Dict:
        """计算收益指标"""
        metrics = {}
        
        # 总收益率
        final_value = daily_nav['total_value'].iloc[-1]
        total_return = (final_value - initial_capital) / initial_capital
        metrics['total_return'] = total_return
        
        # 回测天数
        start_date = datetime.strptime(str(daily_nav['trade_date'].iloc[0]), '%Y%m%d')
        end_date = datetime.strptime(str(daily_nav['trade_date'].iloc[-1]), '%Y%m%d')
        trading_days = (end_date - start_date).days
        
        # 年化收益率（按交易日简化计算：年约250个交易日）
        if trading_days > 0 and len(daily_nav) > 1:
            years = len(daily_nav) / 252  # 年化因子
            if years > 0:
                annual_return = (1 + total_return) ** (1/years) - 1
            else:
                annual_return = total_return
        else:
            annual_return = 0.0
            
        metrics['annual_return'] = annual_return
        metrics['trading_days'] = len(daily_nav)
        metrics['years'] = years if 'years' in dir() else 0
        
        return metrics
    
    def _calc_risk_metrics(self, daily_nav: pd.DataFrame) -> Dict:
        """计算风险指标"""
        metrics = {}
        
        # 计算日收益率
        daily_nav['daily_return'] = daily_nav['nav'].pct_change().fillna(0)
        returns = daily_nav['daily_return'].dropna()
        
        if len(returns) < 2:
            return {
                'max_drawdown': 0.0,
                'volatility': 0.0,
                'sharpe_ratio': 0.0,
                'calmar_ratio': 0.0,
            }
        
        # 最大回撤
        nav_series = daily_nav['nav']
        rolling_max = nav_series.expanding().max()
        drawdown = (nav_series - rolling_max) / rolling_max
        max_drawdown = drawdown.min()
        metrics['max_drawdown'] = max_drawdown
        
        # 波动率（年化）
        daily_vol = returns.std()
        annual_vol = daily_vol * np.sqrt(252)
        metrics['volatility'] = annual_vol
        
        # 夏普比率（无风险利率简化为0）
        annual_return = metrics.get('annual_return', 0)
        if annual_vol > 0:
            sharpe_ratio = annual_return / annual_vol
        else:
            sharpe_ratio = 0.0
        metrics['sharpe_ratio'] = sharpe_ratio
        
        # 卡玛比率
        if max_drawdown < 0:
            calmar_ratio = annual_return / abs(max_drawdown)
        else:
            calmar_ratio = 0.0
        metrics['calmar_ratio'] = calmar_ratio
        
        return metrics
    
    def _calc_benchmark_metrics(self, daily_nav: pd.DataFrame, benchmark_df: pd.DataFrame) -> Dict:
        """计算与基准的对比指标"""
        metrics = {}
        
        # 合并数据
        merged = daily_nav.merge(
            benchmark_df[['trade_date', 'nav']].rename(columns={'nav': 'benchmark_nav'}),
            on='trade_date',
            how='inner'
        )
        
        if merged.empty or len(merged) < 2:
            return {
                'benchmark_return': 0.0,
                'excess_return': 0.0,
                'alpha': 0.0,
                'beta': 0.0,
                'info_ratio': 0.0,
            }
        
        # 基准收益率
        bench_start = merged['benchmark_nav'].iloc[0]
        bench_end = merged['benchmark_nav'].iloc[-1]
        benchmark_return = (bench_end - bench_start) / bench_start
        metrics['benchmark_return'] = benchmark_return
        
        # 超额收益
        strategy_return = (merged['nav'].iloc[-1] - merged['nav'].iloc[0]) / merged['nav'].iloc[0]
        excess_return = strategy_return - benchmark_return
        metrics['excess_return'] = excess_return
        
        # 计算日收益率
        merged['strategy_return'] = merged['nav'].pct_change()
        merged['benchmark_return'] = merged['benchmark_nav'].pct_change()
        
        returns_df = merged[['strategy_return', 'benchmark_return']].dropna()
        
        if len(returns_df) < 10:
            metrics['alpha'] = 0.0
            metrics['beta'] = 0.0
            metrics['info_ratio'] = 0.0
            return metrics
        
        # Beta (Cov(r_s, r_b) / Var(r_b))
        covariance = returns_df['strategy_return'].cov(returns_df['benchmark_return'])
        benchmark_var = returns_df['benchmark_return'].var()
        beta = covariance / benchmark_var if benchmark_var > 0 else 0
        metrics['beta'] = beta
        
        # Alpha (Jensen's Alpha)
        # 简化计算：平均超额收益
        excess_returns = returns_df['strategy_return'] - returns_df['benchmark_return']
        alpha = excess_returns.mean()
        metrics['alpha'] = alpha
        
        # Information Ratio
        tracking_error = excess_returns.std() * np.sqrt(252)  # 年化
        if tracking_error > 0:
            info_ratio = (excess_return / len(returns_df) * 252) / tracking_error
        else:
            info_ratio = 0.0
        metrics['info_ratio'] = info_ratio
        
        return metrics
    
    def _calc_trade_metrics(self, trades: List[Dict]) -> Dict:
        """计算交易指标"""
        metrics = {}
        
        if not trades:
            return {
                'total_trades': 0,
                'win_rate': 0.0,
                'profit_loss_ratio': 0.0,
                'avg_holding_days': 0.0,
                'total_commission': 0.0,
            }
        
        # 总交易次数
        total_trades = len(trades)
        metrics['total_trades'] = total_trades
        
        # 卖出交易
        sell_trades = [t for t in trades if t.get('action') == 'sell']
        
        if sell_trades:
            # 胜率
            win_trades = [t for t in sell_trades if t.get('pnl', 0) > 0]
            win_rate = len(win_trades) / len(sell_trades)
            metrics['win_rate'] = win_rate
            
            # 赢亏比
            avg_win = np.mean([t['pnl'] for t in win_trades]) if win_trades else 0
            loss_trades = [t for t in sell_trades if t.get('pnl', 0) <= 0]
            avg_loss = abs(np.mean([t['pnl'] for t in loss_trades])) if loss_trades else 1
            
            profit_loss_ratio = avg_win / avg_loss if avg_loss > 0 else 0
            metrics['profit_loss_ratio'] = profit_loss_ratio
        else:
            metrics['win_rate'] = 0.0
            metrics['profit_loss_ratio'] = 0.0
        
        # 平均持仓天数（简化估算：总回测天数 / 交易次数 * 2）
        # 这是一个简化估算，实际中需要追踪每笔交易的入场和出场日期
        metrics['avg_holding_days'] = 0.0  # 需要详细交易记录才能准确计算
        
        # 总手续费
        total_commission = sum(t.get('commission', 0) for t in trades)
        metrics['total_commission'] = total_commission
        
        return metrics
