# -*- coding: utf-8 -*-
"""
参数优化器

功能：
1. 网格搜索最优参数
2. 遗传算法优化
3.  Walk-forward 优化
4. 参数敏感性分析
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple, Callable
from dataclasses import dataclass
from concurrent.futures import ProcessPoolExecutor, as_completed
import json

from .intraday_config import IntradayConfig


@dataclass
class OptimizationResult:
    """优化结果"""
    params: Dict
    metrics: Dict
    backtest_result: Optional[object] = None
    
    def __str__(self):
        return f"收益: {self.metrics.get('total_return', 0)*100:.2f}%, 夏普: {self.metrics.get('sharpe_ratio', 0):.3f}"


class ParameterOptimizer:
    """参数优化器"""
    
    def __init__(self, base_config: IntradayConfig):
        self.base_config = base_config
        self.optimization_history = []
        
    def grid_search(self, param_grid: Dict, 
                    backtest_func: Callable,
                    metric: str = 'sharpe_ratio',
                    max_workers: int = 4) -> List[OptimizationResult]:
        """
        网格搜索最优参数
        
        Args:
            param_grid: 参数网格，如 {'stop_loss_pct': [-0.01, -0.02, -0.03]}
            backtest_func: 回测函数，接收config返回result
            metric: 优化目标指标
            max_workers: 并行进程数
        """
        print(f"\n开始网格搜索优化")
        print(f"参数空间: {param_grid}")
        print(f"优化目标: {metric}")
        print("-" * 50)
        
        # 生成参数组合
        param_combinations = self._generate_param_combinations(param_grid)
        print(f"总共 {len(param_combinations)} 组参数需要测试")
        
        results = []
        
        # 并行回测
        with ProcessPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(self._run_backtest_with_params, 
                              params, backtest_func): params 
                for params in param_combinations
            }
            
            for future in as_completed(futures):
                params = futures[future]
                try:
                    result = future.result()
                    if result:
                        results.append(result)
                        print(f"✓ 参数: {params}, {result}")
                except Exception as e:
                    print(f"✗ 参数 {params} 回测失败: {e}")
        
        # 按指标排序
        results.sort(key=lambda x: x.metrics.get(metric, 0), reverse=True)
        
        print(f"\n最优参数:")
        if results:
            best = results[0]
            print(f"  {best}")
            print(f"  参数: {best.params}")
        
        return results
    
    def _generate_param_combinations(self, param_grid: Dict) -> List[Dict]:
        """生成参数组合"""
        import itertools
        
        keys = list(param_grid.keys())
        values = [param_grid[k] for k in keys]
        
        combinations = []
        for combo in itertools.product(*values):
            param_dict = dict(zip(keys, combo))
            combinations.append(param_dict)
        
        return combinations
    
    def _run_backtest_with_params(self, params: Dict, 
                                   backtest_func: Callable) -> Optional[OptimizationResult]:
        """使用指定参数运行回测"""
        try:
            # 创建新配置
            config = self._create_config_with_params(params)
            
            # 运行回测
            result = backtest_func(config)
            
            return OptimizationResult(
                params=params,
                metrics=result.metrics,
                backtest_result=result
            )
        except Exception as e:
            print(f"回测失败: {e}")
            return None
    
    def _create_config_with_params(self, params: Dict) -> IntradayConfig:
        """根据参数创建配置"""
        # 复制基础配置
        config_dict = self.base_config.to_dict()
        
        # 更新参数
        config_dict.update(params)
        
        # 创建新配置
        return IntradayConfig(**config_dict)
    
    def walk_forward_optimization(self, 
                                   param_grid: Dict,
                                   backtest_func: Callable,
                                   train_days: int = 60,
                                   test_days: int = 20,
                                   metric: str = 'sharpe_ratio') -> List[Dict]:
        """
        Walk-forward 优化
        
        避免过拟合的稳健参数优化方法：
        1. 用历史数据训练最优参数
        2. 在未来数据上验证
        3. 滚动窗口重复
        """
        print(f"\n开始 Walk-forward 优化")
        print(f"训练窗口: {train_days}天, 测试窗口: {test_days}天")
        
        # 获取交易日列表
        from core.tushare_client import ts_call
        
        end_date = datetime.now()
        start_date = end_date - timedelta(days=365)  # 1年数据
        
        df = ts_call('trade_cal',
                     exchange='SSE',
                     start_date=start_date.strftime('%Y%m%d'),
                     end_date=end_date.strftime('%Y%m%d'),
                     fields='cal_date,is_open')
        
        if df.empty:
            return []
        
        trade_dates = df[df['is_open'] == 1]['cal_date'].tolist()
        
        # 滚动优化
        results = []
        
        for i in range(0, len(trade_dates) - train_days - test_days, test_days):
            train_start = trade_dates[i]
            train_end = trade_dates[i + train_days]
            test_start = trade_dates[i + train_days]
            test_end = trade_dates[i + train_days + test_days]
            
            print(f"\n窗口 {i//test_days + 1}:")
            print(f"  训练: {train_start} 至 {train_end}")
            print(f"  测试: {test_start} 至 {test_end}")
            
            # 训练期优化
            train_config = IntradayConfig(**self.base_config.to_dict())
            train_config.start_date = train_start
            train_config.end_date = train_end
            
            # 简化版网格搜索
            best_params = self._quick_grid_search(param_grid, backtest_func, 
                                                   train_config, metric)
            
            # 测试期验证
            test_config = self._create_config_with_params(best_params)
            test_config.start_date = test_start
            test_config.end_date = test_end
            
            test_result = backtest_func(test_config)
            
            results.append({
                'window': i // test_days + 1,
                'train_params': best_params,
                'test_metrics': test_result.metrics,
                'is_consistent': self._check_consistency(
                    train_config, test_result.metrics, metric
                )
            })
        
        return results
    
    def _quick_grid_search(self, param_grid: Dict, backtest_func: Callable,
                           config: IntradayConfig, metric: str) -> Dict:
        """快速网格搜索（简化版）"""
        param_combinations = self._generate_param_combinations(param_grid)
        
        best_params = {}
        best_score = -np.inf
        
        for params in param_combinations[:10]:  # 限制组合数量
            test_config = IntradayConfig(**config.to_dict())
            for k, v in params.items():
                setattr(test_config, k, v)
            
            try:
                result = backtest_func(test_config)
                score = result.metrics.get(metric, 0)
                
                if score > best_score:
                    best_score = score
                    best_params = params
            except:
                continue
        
        return best_params
    
    def _check_consistency(self, train_metrics: Dict, test_metrics: Dict, 
                          metric: str) -> bool:
        """检查训练集和测试集表现是否一致"""
        train_score = train_metrics.get(metric, 0)
        test_score = test_metrics.get(metric, 0)
        
        # 如果测试集表现不差于训练集的50%，认为是一致的
        if train_score > 0:
            return test_score >= train_score * 0.5
        else:
            return test_score >= train_score * 1.5
    
    def sensitivity_analysis(self, param_name: str, 
                            param_range: List,
                            backtest_func: Callable) -> pd.DataFrame:
        """
        参数敏感性分析
        
        分析单个参数对策略表现的影响
        """
        print(f"\n参数敏感性分析: {param_name}")
        print(f"测试范围: {param_range}")
        
        results = []
        
        for value in param_range:
            config = IntradayConfig(**self.base_config.to_dict())
            setattr(config, param_name, value)
            
            try:
                result = backtest_func(config)
                
                results.append({
                    'param_value': value,
                    'total_return': result.metrics.get('total_return', 0),
                    'sharpe_ratio': result.metrics.get('sharpe_ratio', 0),
                    'max_drawdown': result.metrics.get('max_drawdown', 0),
                    'win_rate': result.metrics.get('success_rate', 0),
                })
            except Exception as e:
                print(f"参数 {value} 测试失败: {e}")
        
        df = pd.DataFrame(results)
        
        # 打印结果
        print("\n敏感性分析结果:")
        print(df.to_string(index=False))
        
        return df
    
    def adaptive_parameter_update(self, recent_trades: List[Dict],
                                   current_params: Dict,
                                   performance_threshold: float = 0.5) -> Dict:
        """
        自适应参数更新
        
        根据近期交易表现动态调整参数
        """
        if len(recent_trades) < 10:
            return current_params
        
        # 计算近期表现
        recent_pnl = [t.get('pnl', 0) for t in recent_trades if t.get('action') == 'sell']
        win_rate = sum(1 for p in recent_pnl if p > 0) / len(recent_pnl)
        avg_pnl = np.mean(recent_pnl)
        
        new_params = current_params.copy()
        
        # 根据表现调整参数
        if win_rate < performance_threshold:
            print(f"近期胜率 {win_rate:.2%} 低于阈值，收紧止损")
            # 收紧止损
            if 'stop_loss_pct' in new_params:
                new_params['stop_loss_pct'] *= 0.8  # 更严格的止损
            
            # 降低仓位
            if 'max_position_value' in new_params:
                new_params['max_position_value'] *= 0.8
        
        elif avg_pnl < 0:
            print(f"近期平均盈亏 {avg_pnl:.2f} 为负，减少交易频率")
            # 减少交易频率
            if 'max_daily_trades' in new_params:
                new_params['max_daily_trades'] = int(new_params['max_daily_trades'] * 0.8)
        
        else:
            print(f"近期表现良好，保持当前参数")
        
        return new_params
    
    def save_optimization_result(self, results: List[OptimizationResult], 
                                  filename: str = None):
        """保存优化结果"""
        if filename is None:
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            filename = f"optimization_result_{timestamp}.json"
        
        output_path = Path(__file__).parent / 'optimization_results'
        output_path.mkdir(exist_ok=True)
        
        data = []
        for r in results:
            data.append({
                'params': r.params,
                'metrics': r.metrics
            })
        
        with open(output_path / filename, 'w') as f:
            json.dump(data, f, indent=2)
        
        print(f"\n优化结果已保存: {output_path / filename}")


# 预设优化配置
OPTIMIZATION_PRESETS = {
    'stop_levels': {
        'stop_loss_pct': [-0.005, -0.01, -0.015, -0.02, -0.03],
        'stop_profit_pct': [0.02, 0.03, 0.05, 0.08, 0.10],
        'trailing_stop_pct': [0.01, 0.02, 0.03, 0.05],
    },
    'position_sizing': {
        'max_positions': [3, 5, 7, 10],
        'max_position_value': [0.1, 0.15, 0.2, 0.25, 0.3],
    },
    'timing': {
        'time_stop_minutes': [15, 20, 30, 45, 60],
        'close_before_end_minutes': [2, 3, 5, 10],
    }
}
