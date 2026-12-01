"""
回测引擎 — 驱动整个回测流程

职责：
1. 加载历史数据
2. 按日期迭代执行策略
3. 调用模拟交易模块
4. 生成回测结果
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Callable
from dataclasses import dataclass, field

from core.tushare_client import ts_call, get_stock_basic
from .simulator import TradeSimulator, Position
from .metrics import PerformanceMetrics


@dataclass
class BacktestConfig:
    """回测配置"""
    start_date: str = '20200101'
    end_date: str = ''  # 空表示至今
    initial_capital: float = 1000000.0  # 初始资金100万
    commission_rate: float = 0.0003     # 手续费万3
    slippage: float = 0.0001            # 滑点万1
    max_positions: int = 10             # 最大持仓数
    position_size: float = 0.1          # 单仓仓位10%
    benchmark: str = '000300.SH'        # 沪深300基准


@dataclass
class BacktestResult:
    """回测结果"""
    config: BacktestConfig
    trades: List[Dict] = field(default_factory=list)
    daily_nav: pd.DataFrame = field(default_factory=pd.DataFrame)
    positions_history: List[Dict] = field(default_factory=list)
    metrics: Dict = field(default_factory=dict)
    
    def summary(self) -> str:
        """生成回测摘要报告"""
        if not self.metrics:
            return "无回测结果"
        
        m = self.metrics
        return f"""
========================================
OpenClaw 回测报告
========================================
回测周期: {self.config.start_date} 至 {self.config.end_date or '今'}
初始资金: {self.config.initial_capital/10000:.1f}万

--- 收益指标 ---
总收益率: {m.get('total_return', 0)*100:.2f}%
年化收益率: {m.get('annual_return', 0)*100:.2f}%
基准收益率: {m.get('benchmark_return', 0)*100:.2f}%
超额收益: {m.get('excess_return', 0)*100:.2f}%

--- 风险指标 ---
最大回撤: {m.get('max_drawdown', 0)*100:.2f}%
波动率: {m.get('volatility', 0)*100:.2f}%
夏普比率: {m.get('sharpe_ratio', 0):.3f}
卡玛比率: {m.get('calmar_ratio', 0):.3f}

--- 交易指标 ---
总交易次数: {m.get('total_trades', 0)}
胜率: {m.get('win_rate', 0)*100:.2f}%
赢亏比: {m.get('profit_loss_ratio', 0):.2f}
平均持仓天数: {m.get('avg_holding_days', 0):.1f}

--- 策略评价 ---
Alpha: {m.get('alpha', 0):.4f}
Beta: {m.get('beta', 0):.4f}
Information Ratio: {m.get('info_ratio', 0):.3f}
========================================
"""


class BacktestEngine:
    """回测引擎"""
    
    def __init__(self, config: Optional[BacktestConfig] = None):
        self.config = config or BacktestConfig()
        self.simulator = TradeSimulator(self.config)
        self.metrics = PerformanceMetrics()
        
        # 股票基础信息缓存
        self._stock_basic = None
        
    def _get_stock_basic(self) -> pd.DataFrame:
        """获取股票基础信息"""
        if self._stock_basic is None:
            self._stock_basic = get_stock_basic()
        return self._stock_basic
        
    def _get_trade_dates(self) -> List[str]:
        """获取交易日列表"""
        end_date = self.config.end_date or datetime.now().strftime('%Y%m%d')
        
        df = ts_call('trade_cal', 
                     exchange='SSE',
                     start_date=self.config.start_date,
                     end_date=end_date,
                     fields='cal_date,is_open')
        
        if df.empty:
            return []
            
        # 只取开盘日
        df = df[df['is_open'] == 1].sort_values('cal_date')
        return df['cal_date'].tolist()
    
    def _get_daily_data(self, trade_date: str) -> pd.DataFrame:
        """获取某交易日全市场数据"""
        df = ts_call('daily', trade_date=trade_date)
        if df.empty:
            return df
            
        # 过滤：排除科创板、北交所、ST、新股
        basics = self._get_stock_basic()
        
        # 排除科创板(688)和北交所(8开头)
        df = df[~df['ts_code'].str.startswith('688')]
        df = df[~df['ts_code'].str.startswith('8')]
        df = df[~df['ts_code'].str.startswith('4')]
        df = df[~df['ts_code'].str.startswith('83')]
        df = df[~df['ts_code'].str.startswith('87')]
        df = df[~df['ts_code'].str.startswith('92')]
        
        # 排除ST
        if not basics.empty:
            st_codes = basics[basics['name'].str.contains('ST|退市|*', na=False, regex=False)]['ts_code'].tolist()
            df = df[~df['ts_code'].isin(st_codes)]
            
        # 排除上市不足60天
        cutoff = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=60)).strftime('%Y%m%d')
        new_codes = basics[basics['list_date'] > cutoff]['ts_code'].tolist()
        df = df[~df['ts_code'].isin(new_codes)]
        
        return df
    
    def _get_benchmark_data(self) -> pd.DataFrame:
        """获取基准数据（沪深300）"""
        end_date = self.config.end_date or datetime.now().strftime('%Y%m%d')
        
        df = ts_call('index_daily', 
                     ts_code=self.config.benchmark,
                     start_date=self.config.start_date,
                     end_date=end_date)
        
        if df.empty:
            return df
            
        df = df.sort_values('trade_date')
        df['nav'] = (1 + df['pct_chg']/100).cumprod()
        return df[['trade_date', 'close', 'pct_chg', 'nav']]
    
    def run(self, strategy_func: Callable, strategy_name: str = "策略") -> BacktestResult:
        """
        执行回测
        
        Args:
            strategy_func: 策略函数，接受(date, daily_df) 返回信号列表
            strategy_name: 策略名称
        """
        print(f"开始回测: {strategy_name}")
        print(f"回测周期: {self.config.start_date} 至 {self.config.end_date or '今'}")
        print(f"初始资金: {self.config.initial_capital/10000:.1f}万")
        print("-" * 50)
        
        # 获取交易日列表
        trade_dates = self._get_trade_dates()
        if not trade_dates:
            print("错误: 无法获取交易日")
            return BacktestResult(config=self.config)
            
        print(f"总共 {len(trade_dates)} 个交易日")
        
        # 每日净值记录
        daily_records = []
        
        # 按日期迭代
        for i, trade_date in enumerate(trade_dates):
            if i % 60 == 0:
                print(f"回测进度: {i}/{len(trade_dates)} - {trade_date}")
                
            # 1. 获取当日数据
            daily_df = self._get_daily_data(trade_date)
            if daily_df.empty:
                continue
                
            # 2. 调用策略获取信号
            signals = strategy_func(trade_date, daily_df)
            
            # 3. 执行交易
            self.simulator.execute_signals(trade_date, signals, daily_df)
            
            # 4. 更新持仓市值
            self.simulator.update_positions(trade_date, daily_df)
            
            # 5. 记录净值
            nav = self.simulator.get_nav()
            daily_records.append({
                'trade_date': trade_date,
                'nav': nav,
                'cash': self.simulator.cash,
                'position_value': self.simulator.position_value,
                'total_value': self.simulator.total_value
            })
            
        # 回测结束
        print(f"回测完成: 最终净值 {self.simulator.get_nav():.4f}")
        
        # 构建结果
        result = BacktestResult(
            config=self.config,
            trades=self.simulator.trades,
            daily_nav=pd.DataFrame(daily_records),
            positions_history=self.simulator.positions_history
        )
        
        # 计算绩效指标
        benchmark_df = self._get_benchmark_data()
        result.metrics = self.metrics.calculate(
            result.daily_nav,
            result.trades,
            benchmark_df,
            self.config.initial_capital
        )
        
        return result
    
    def reset(self):
        """重置回测状态"""
        self.simulator.reset()
