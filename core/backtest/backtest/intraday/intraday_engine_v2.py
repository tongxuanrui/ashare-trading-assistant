# -*- coding: utf-8 -*-
"""
OpenClaw集成版回测引擎

与现有系统深度集成：
- 使用 minute_data_manager 读取数据库分钟数据
- 对接 database.py 持仓管理
- 集成 scorer.py 选股信号
- 使用 watchlist 股票池
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Callable, Tuple
from dataclasses import dataclass, field

# OpenClaw核心模块
from core.tushare_client import ts_call
from core.indicators import calc_atr
from core.minute_data_manager import get_minute_data_for_date, has_minute_data
from core.database import get_current_holdings, add_pick, get_picks
from core.config import get_watchlist

from .intraday_config import IntradayConfig
from .t0_simulator import T0Simulator
from .dynamic_stop import DynamicStopManager


@dataclass
class IntradayResult:
    """日内回测结果"""
    config: IntradayConfig
    daily_returns: pd.DataFrame = field(default_factory=pd.DataFrame)
    all_trades: List[Dict] = field(default_factory=list)
    daily_stats: List[Dict] = field(default_factory=list)
    metrics: Dict = field(default_factory=dict)
    picks: List[Dict] = field(default_factory=list)  # 选股记录
    
    def summary(self) -> str:
        """生成回测报告"""
        if not self.metrics:
            return "无回测结果"
        
        m = self.metrics
        return f"""
========================================
OpenClaw集成回测报告
========================================
回测模式: {self.config.trade_mode.upper()}交易
回测周期: {self.config.start_date} 至 {self.config.end_date or '今'}
初始资金: {self.config.initial_capital/10000:.1f}万
选股次数: {len(self.picks)}

--- 收益指标 ---
总收益率: {m.get('total_return', 0)*100:.2f}%
年化收益率: {m.get('annual_return', 0)*100:.2f}%
日均交易次数: {m.get('avg_daily_trades', 0):.1f}

--- 风险指标 ---
最大回撤: {m.get('max_drawdown', 0)*100:.2f}%
日均波动: {m.get('daily_volatility', 0)*100:.2f}%
夏普比率: {m.get('sharpe_ratio', 0):.3f}

--- 交易指标 ---
总交易次数: {m.get('total_trades', 0)}
成功率: {m.get('success_rate', 0)*100:.2f}%
平均盈亏: {m.get('avg_pnl', 0):.2f}元
平均持仓时长: {m.get('avg_holding_minutes', 0):.1f}分钟

--- 费用统计 ---
手续费: {m.get('total_commission', 0):.2f}元
印花税: {m.get('total_stamp_duty', 0):.2f}元
滑点成本: {m.get('total_slippage', 0):.2f}元
总费用率: {m.get('total_cost_rate', 0)*100:.2f}%
========================================
"""


class OpenClawBacktestEngine:
    """OpenClaw集成版回测引擎"""
    
    def __init__(self, config: IntradayConfig, use_database: bool = True):
        self.config = config
        self.simulator = T0Simulator(config)
        self.stop_manager = DynamicStopManager(config)
        self.use_database = use_database
        
        # 股票池（从watchlist或手动设置）
        self.stock_universe: List[str] = []
        
        # 选股记录（保存到数据库）
        self.backtest_picks: List[Dict] = []
        
    def set_stock_universe(self, codes: List[str]):
        """设置回测股票池"""
        self.stock_universe = codes
        
    def load_watchlist(self):
        """从配置加载watchlist作为股票池"""
        self.stock_universe = get_watchlist()
        print(f"[回测] 加载watchlist: {len(self.stock_universe)} 只股票")
        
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
        
        df = df[df['is_open'] == 1].sort_values('cal_date')
        return df['cal_date'].tolist()
    
    def _get_minute_data_from_db(self, ts_code: str, trade_date: str) -> pd.DataFrame:
        """
        从数据库获取分钟数据（OpenClaw集成）
        """
        try:
            # 从数据库读取
            rows = get_minute_data_for_date(ts_code, trade_date)
            
            if not rows:
                return pd.DataFrame()
            
            # 转换为DataFrame
            df = pd.DataFrame(rows, columns=[
                'ts_code', 'trade_date', 'trade_time', 'open', 'high', 'low', 'close', 'volume', 'amount'
            ])
            
            return df
        except Exception as e:
            print(f"[警告] 从数据库获取分钟数据失败 {ts_code} {trade_date}: {e}")
            return pd.DataFrame()
    
    def _get_minute_data_from_api(self, ts_code: str, trade_date: str) -> pd.DataFrame:
        """
        从Tushare API获取分钟数据（备用）
        """
        try:
            df = ts_call('stk_mins', ts_code=ts_code, trade_date=trade_date)
            if df.empty:
                return df
            df = df.sort_values('trade_time')
            return df
        except Exception as e:
            print(f"[警告] API获取分钟数据失败 {ts_code} {trade_date}: {e}")
            return pd.DataFrame()
    
    def _get_minute_data(self, ts_code: str, trade_date: str) -> pd.DataFrame:
        """
        获取分钟数据（优先数据库，备用API）
        """
        if self.use_database:
            df = self._get_minute_data_from_db(ts_code, trade_date)
            if not df.empty:
                return df
            print(f"[提示] 数据库无数据，尝试API: {ts_code} {trade_date}")
        
        return self._get_minute_data_from_api(ts_code, trade_date)
    
    def _get_daily_universe(self, trade_date: str) -> pd.DataFrame:
        """
        获取当日可交易品种（从股票池）
        """
        if not self.stock_universe:
            # 如果没有设置股票池，尝试加载watchlist
            self.load_watchlist()
        
        if not self.stock_universe:
            print("[错误] 未设置股票池且watchlist为空")
            return pd.DataFrame()
        
        # 获取日线数据
        stocks_data = []
        for code in self.stock_universe:
            try:
                df = ts_call('daily', ts_code=code, trade_date=trade_date)
                if not df.empty:
                    stocks_data.append(df)
            except:
                continue
        
        if not stocks_data:
            return pd.DataFrame()
        
        df = pd.concat(stocks_data, ignore_index=True)
        
        # 获取基本信息
        try:
            basics = ts_call('stock_basic', exchange='', list_status='L')
            if not basics.empty:
                df = df.merge(basics[['ts_code', 'name', 'industry']], on='ts_code', how='left')
        except:
            pass
        
        # 筛选条件
        df = df[df['amount'] >= self.config.min_amount]
        df = df[df['pct_chg'].abs() <= 10]
        
        if 'name' in df.columns:
            # 排除ST和退市股票
            df = df[~df['name'].str.contains('ST', na=False)]
            df = df[~df['name'].str.contains('退市', na=False)]
        
        return df
    
    def _calculate_volatility(self, minute_df: pd.DataFrame, window: int = 20) -> float:
        """计算波动率"""
        if len(minute_df) < window:
            return 0.0
        
        returns = minute_df['close'].pct_change().dropna()
        if len(returns) < 5:
            return 0.0
        
        return returns.tail(window).std()
    
    def _calculate_atr(self, minute_df: pd.DataFrame, period: int = 14) -> float:
        """计算分钟级ATR"""
        if len(minute_df) < period + 1:
            return 0.0
        
        high = minute_df['high']
        low = minute_df['low']
        close = minute_df['close']
        
        prev_close = close.shift(1)
        
        tr1 = high - low
        tr2 = (high - prev_close).abs()
        tr3 = (low - prev_close).abs()
        
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(window=period).mean().iloc[-1]
        
        return atr if not np.isnan(atr) else 0.0
    
    def _check_trading_time(self, time_str: str) -> bool:
        """检查是否在交易时间内"""
        return self.config.trade_start_time <= time_str <= self.config.trade_end_time
    
    def _is_close_time(self, time_str: str) -> bool:
        """检查是否是收盘前平仓时间"""
        hour = int(time_str[:2])
        minute = int(time_str[2:])
        total_minutes = hour * 60 + minute
        
        end_hour = int(self.config.trade_end_time[:2])
        end_minute = int(self.config.trade_end_time[2:])
        end_total = end_hour * 60 + end_minute
        
        return total_minutes >= end_total - self.config.close_before_end_minutes
    
    def run(self, signal_generator: Callable, strategy_name: str = "OpenClaw回测") -> IntradayResult:
        """
        执行回测
        
        Args:
            signal_generator: 信号生成函数(date, time, data) -> signals
            strategy_name: 策略名称
        """
        print(f"\n{'='*60}")
        print(f"  OpenClaw集成回测: {strategy_name}")
        print(f"{'='*60}")
        print(f"  交易模式: {self.config.trade_mode}")
        print(f"  数据源: {'数据库' if self.use_database else 'API'}")
        print(f"  股票池: {len(self.stock_universe)} 只")
        print(f"  回测周期: {self.config.start_date} 至 {self.config.end_date or '今'}")
        print(f"  初始资金: {self.config.initial_capital/10000:.1f}万")
        print(f"{'='*60}\n")
        
        # 获取交易日
        trade_dates = self._get_trade_dates()
        if not trade_dates:
            print("错误: 无法获取交易日")
            return IntradayResult(config=self.config)
        
        print(f"总共 {len(trade_dates)} 个交易日")
        
        daily_results = []
        
        # 逐日回测
        for i, trade_date in enumerate(trade_dates):
            if i % 10 == 0:
                print(f"\n回测进度: {i+1}/{len(trade_dates)} - {trade_date}")
            
            daily_result = self._backtest_one_day(trade_date, signal_generator)
            daily_results.append(daily_result)
            
            if (i + 1) % 10 == 0:
                self._print_progress(daily_results)
        
        # 回测结束
        print(f"\n{'='*60}")
        print("回测完成")
        print(f"{'='*60}")
        
        # 保存选股记录到数据库
        self._save_picks_to_db()
        
        # 构建结果
        result = IntradayResult(
            config=self.config,
            daily_returns=pd.DataFrame(daily_results),
            all_trades=self.simulator.trades,
            daily_stats=self.simulator.daily_stats,
            picks=self.backtest_picks
        )
        
        result.metrics = self._calculate_metrics(result)
        
        return result
    
    def _backtest_one_day(self, trade_date: str, signal_generator: Callable) -> Dict:
        """回测单个交易日"""
        self.simulator.update_date(trade_date)
        
        universe = self._get_daily_universe(trade_date)
        
        if universe.empty:
            return {
                'date': trade_date,
                'return': 0.0,
                'nav': self.simulator.get_nav(),
                'trades': 0
            }
        
        # 对每个品种回测
        for _, stock in universe.iterrows():
            ts_code = stock['ts_code']
            name = stock.get('name', ts_code)
            
            # 获取分钟数据（优先数据库）
            minute_df = self._get_minute_data(ts_code, trade_date)
            if minute_df.empty:
                continue
            
            # 逐分钟处理
            for _, row in minute_df.iterrows():
                trade_time = str(row['trade_time'])
                if len(trade_time) == 6:  # HHMMSS格式转HHMM
                    trade_time = trade_time[:4]
                
                if not self._check_trading_time(trade_time):
                    continue
                
                current_price = row['close']
                self.simulator.update_prices({ts_code: current_price})
                
                # 止盈止损检查
                if ts_code in self.simulator.positions:
                    position = self.simulator.positions[ts_code]
                    sellable = position.get_sellable_shares(trade_date, self.config.trade_mode)
                    if sellable <= 0:
                        continue
                    
                    stop_type, stop_price = self.stop_manager.update_price(ts_code, current_price, trade_time)
                    if stop_type:
                        self.simulator.sell(ts_code, name, trade_time, stop_price, sellable)
                        self.stop_manager.remove_position(ts_code)
                        continue
                
                # 收盘平仓
                if self.config.close_positions_before_end and self._is_close_time(trade_time):
                    if ts_code in self.simulator.positions:
                        position = self.simulator.positions[ts_code]
                        sellable = position.get_sellable_shares(trade_date, self.config.trade_mode)
                        if sellable > 0:
                            self.simulator.sell(ts_code, name, trade_time, current_price, sellable)
                            self.stop_manager.remove_position(ts_code)
                    continue
                
                # 生成交易信号
                signals = signal_generator(trade_date, trade_time, row, stock)
                
                if signals:
                    for signal in signals:
                        action = signal.get('action')
                        
                        if action == 'buy':
                            # 记录选股
                            self.backtest_picks.append({
                                'date': trade_date,
                                'code': ts_code,
                                'name': name,
                                'strategy': signal.get('strategy', 'unknown'),
                                'score': signal.get('score')
                            })
                            
                            volatility = self._calculate_volatility(minute_df[minute_df['trade_time'] <= row['trade_time']])
                            success = self.simulator.buy(
                                ts_code, name, trade_time, current_price,
                                volatility=volatility, volume=row.get('volume', 0)
                            )
                            
                            if success:
                                atr = self._calculate_atr(minute_df[minute_df['trade_time'] <= row['trade_time']])
                                self.stop_manager.set_position(ts_code, current_price, trade_time, atr)
                        
                        elif action == 'sell':
                            if ts_code in self.simulator.positions:
                                position = self.simulator.positions[ts_code]
                                sellable = position.get_sellable_shares(trade_date, self.config.trade_mode)
                                if sellable > 0:
                                    success = self.simulator.sell(
                                        ts_code, name, trade_time, current_price,
                                        shares=sellable,
                                        volatility=self._calculate_volatility(minute_df)
                                    )
                                    if success:
                                        self.stop_manager.remove_position(ts_code)
        
        # 收盘强制平仓
        if self.config.close_positions_before_end:
            for ts_code, pos in list(self.simulator.positions.items()):
                sellable = pos.get_sellable_shares(trade_date, self.config.trade_mode)
                if sellable > 0:
                    last_price = self.simulator.current_prices.get(ts_code, pos.avg_cost)
                    self.simulator.sell(ts_code, pos.name, self.config.trade_end_time, last_price, sellable)
                    self.stop_manager.remove_position(ts_code)
        
        return {
            'date': trade_date,
            'return': self.simulator.get_nav() - 1.0,
            'nav': self.simulator.get_nav(),
            'trades': self.simulator.today_trade_count,
            'cash': self.simulator.cash,
            'position_value': self.simulator.position_value
        }
    
    def _save_picks_to_db(self):
        """保存选股记录到数据库"""
        if not self.backtest_picks:
            return
        
        print(f"\n[回测] 保存 {len(self.backtest_picks)} 条选股记录到数据库...")
        for pick in self.backtest_picks:
            try:
                add_pick(
                    date_str=pick['date'],
                    code=pick['code'],
                    name=pick['name'],
                    strategy=pick['strategy'],
                    score=pick.get('score')
                )
            except Exception as e:
                print(f"[警告] 保存选股记录失败: {e}")
    
    def _calculate_metrics(self, result: IntradayResult) -> Dict:
        """计算绩效指标"""
        metrics = {}
        
        if not result.all_trades:
            return metrics
        
        trades_df = pd.DataFrame(result.all_trades)
        
        final_nav = result.daily_returns['nav'].iloc[-1] if not result.daily_returns.empty else 1.0
        metrics['total_return'] = final_nav - 1.0
        
        days = len(result.daily_returns)
        if days > 0:
            metrics['annual_return'] = (final_nav ** (252 / days)) - 1
        
        metrics['total_trades'] = len(result.all_trades)
        metrics['avg_daily_trades'] = len(result.all_trades) / max(days, 1)
        
        sell_trades = [t for t in result.all_trades if t.get('action') == 'sell']
        if sell_trades:
            win_trades = [t for t in sell_trades if t.get('pnl', 0) > 0]
            metrics['success_rate'] = len(win_trades) / len(sell_trades)
            metrics['avg_pnl'] = np.mean([t.get('pnl', 0) for t in sell_trades])
        
        if not result.daily_returns.empty:
            returns = result.daily_returns['return']
            metrics['daily_volatility'] = returns.std()
            metrics['max_drawdown'] = (result.daily_returns['nav'] / result.daily_returns['nav'].cummax() - 1).min()
            
            if metrics['daily_volatility'] > 0:
                metrics['sharpe_ratio'] = metrics['annual_return'] / (metrics['daily_volatility'] * np.sqrt(252))
        
        metrics['total_commission'] = sum(t.get('commission', 0) for t in result.all_trades)
        metrics['total_stamp_duty'] = sum(t.get('stamp_duty', 0) for t in result.all_trades)
        metrics['total_slippage'] = sum(t.get('slippage', 0) for t in result.all_trades)
        
        total_cost = metrics['total_commission'] + metrics['total_stamp_duty']
        metrics['total_cost_rate'] = total_cost / self.config.initial_capital
        
        return metrics
    
    def _print_progress(self, daily_results: List[Dict]):
        """打印进度"""
        if not daily_results:
            return
        
        last = daily_results[-1]
        print(f"  当前净值: {last.get('nav', 1.0):.4f}, 累计收益: {(last.get('nav', 1.0)-1)*100:.2f}%")
        print(f"  当日交易: {last.get('trades', 0)} 次, 现金: {last.get('cash', 0)/10000:.1f}万")
