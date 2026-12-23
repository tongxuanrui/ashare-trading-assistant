"""回测引擎 — 历史回测核心逻辑"""
import io
import os
import pickle
import contextlib
from datetime import datetime

import numpy as np
import pandas as pd

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CACHE_DIR = os.path.join(SCRIPTS_DIR, "data", "score_cache")
BENCHMARK = "399300.SZ"  # 沪深300
COMMISSION = 0.001  # 手续费 0.1%（买卖合计）
SLIPPAGE = 0.001    # 滑点 0.1%


class MissingBacktestAdapter(RuntimeError):
    """旧回测需要公开仓库未包含的行情与评分实现。"""


class BacktestEngine:

    def __init__(self, config_path: str = None):
        try:
            import utils.data_fetcher as data_fetcher
            from stock_scorer import score_stock, load_config
        except ModuleNotFoundError as exc:
            if exc.name not in {"utils", "utils.data_fetcher", "stock_scorer"}:
                raise
            raise MissingBacktestAdapter(
                "旧回测依赖未随公开版提供的 utils.data_fetcher 和 stock_scorer。"
                "仅回看单条历史信号可用 python -m ashare_assistant outcome --help。"
            ) from exc
        self._df = data_fetcher
        self._score_stock = score_stock
        if config_path:
            import json
            with open(config_path, 'r', encoding='utf-8') as f:
                self._config = json.load(f)
        else:
            self._config = load_config()
        self._weights = self._config.get("weights", {
            "trend": 0.25, "capital": 0.25, "position": 0.20,
            "volume": 0.15, "sector": 0.15,
        })
        self._trade_cal_cache = None
        self._daily_cache = {}
        self._benchmark_cache = {}
        os.makedirs(CACHE_DIR, exist_ok=True)

    # --- public ---

    def run(self, stock_pool: list, start_date: str, end_date: str,
            hold_days: int = 5, score_threshold: float = 80,
            stop_loss: float = None, take_profit: float = None,
            market_filter: bool = False, max_atr: float = None,
            dynamic_hold: bool = False,
            initial_capital: float = 100000) -> list:
        """执行回测，返回交易记录列表
        
        Args:
            stop_loss: 止损比例，如 -5 表示跌5%止损，None表示不止损
            take_profit: 止盈比例，如 10 表示涨10%止盈，None表示不止盈
            market_filter: 是否启用大盘过滤（沪深300<MA20时不交易）
            max_atr: 最大ATR比例，如5表示ATR>5%的股票跳过
            dynamic_hold: 动态持有期，盈利持有7天，亏损3天
        """
        trade_dates = self._get_trade_dates(start_date, end_date)
        if not trade_dates:
            print("回测区间内无交易日")
            return []

        # 预加载大盘日线
        self._load_benchmark(start_date, end_date)

        trades = []
        total_days = len(trade_dates)

        for idx, date in enumerate(trade_dates):
            print(f"\r  回测进度: {idx+1}/{total_days} ({date})", end="", flush=True)

            # 大盘过滤：沪深300<MA20时不交易
            if market_filter and not self._check_market_condition(date):
                continue

            # 获取板块排名（用于评分）
            sector_ranking = self._get_sector_ranking_safe(date)

            for ts_code in stock_pool:
                # ATR过滤：跳过高波动股票
                if max_atr is not None:
                    atr = self._get_atr(ts_code, date)
                    if atr is not None and atr > max_atr:
                        continue
                
                score_data = self._get_score(ts_code, date, sector_ranking, market_adjust=True)
                if score_data is None or np.isnan(score_data.get("total", float("nan"))):
                    continue
                total_score = score_data["total"]
                if total_score < score_threshold:
                    continue

                # 获取买入日收盘价
                buy_price = self._get_close(ts_code, date)
                if buy_price is None:
                    continue

                # 确定卖出日期和价格
                sell_date, sell_price, exit_reason = self._determine_exit(
                    ts_code, date, buy_price, hold_days, trade_dates, 
                    stop_loss, take_profit, dynamic_hold
                )
                if sell_date is None or sell_price is None:
                    continue

                # 计算收益（含手续费+滑点）
                actual_buy = buy_price * (1 + SLIPPAGE / 2)
                actual_sell = sell_price * (1 - SLIPPAGE / 2)
                ret = (actual_sell / actual_buy - 1) * 100 - COMMISSION * 100

                # 大盘同期收益
                bench_buy = self._get_benchmark_close(date)
                bench_sell = self._get_benchmark_close(sell_date)
                if bench_buy and bench_sell:
                    market_ret = (bench_sell / bench_buy - 1) * 100
                else:
                    market_ret = 0

                trade_record = {
                    "date": date,
                    "stock": ts_code,
                    "name": score_data.get("name", ts_code),
                    "score": total_score,
                    "buy_price": round(buy_price, 2),
                    "sell_price": round(sell_price, 2),
                    "return_pct": round(ret, 2),
                    "market_return": round(market_ret, 2),
                    "excess_return": round(ret - market_ret, 2),
                    "exit_reason": exit_reason,
                    "factor_scores": {
                        "trend": score_data.get("trend"),
                        "capital": score_data.get("capital"),
                        "position": score_data.get("position"),
                        "volume": score_data.get("volume"),
                        "sector": score_data.get("sector"),
                    },
                }
                if stop_loss is not None:
                    trade_record["stop_loss"] = stop_loss
                if take_profit is not None:
                    trade_record["take_profit"] = take_profit
                trades.append(trade_record)

        print()  # 换行
        trades.sort(key=lambda t: t["date"])
        return trades

    def _determine_exit(self, ts_code: str, buy_date: str, buy_price: float,
                        hold_days: int, trade_dates: list, 
                        stop_loss: float = None, take_profit: float = None,
                        dynamic_hold: bool = False):
        """确定退出时机：止损、止盈或持有到期
        
        Args:
            dynamic_hold: 动态持有期，盈利时延长持有，亏损时缩短
        """
        buy_idx = trade_dates.index(buy_date)
        if buy_idx < 0:
            return None, None, None
        
        # 动态持有期：盈利7天，亏损3天
        if dynamic_hold:
            loss_hold_days = 3
            profit_hold_days = 7
        else:
            loss_hold_days = profit_hold_days = hold_days
        
        # 止损价和止盈价
        stop_price = buy_price * (1 + stop_loss / 100) if stop_loss is not None else None
        profit_price = buy_price * (1 + take_profit / 100) if take_profit is not None else None
        
        # 先按标准持有期遍历，检测是否盈利
        is_profitable = False
        for i in range(1, hold_days + 1):
            check_idx = buy_idx + i
            if check_idx >= len(trade_dates):
                break
            
            check_date = trade_dates[check_idx]
            check_price = self._get_close(ts_code, check_date)
            
            if check_price is None:
                continue
            
            # 检查是否触发止盈
            if profit_price is not None and check_price >= profit_price:
                return check_date, check_price, "止盈"
            
            # 检查是否触发止损
            if stop_price is not None and check_price <= stop_price:
                return check_date, check_price, "止损"
            
            # 标记是否盈利
            if check_price > buy_price:
                is_profitable = True
        
        # 确定最终持有期
        final_hold_days = profit_hold_days if is_profitable else loss_hold_days
        
        # 持有到期
        sell_idx = buy_idx + final_hold_days
        if sell_idx >= len(trade_dates):
            return None, None, None
        sell_date = trade_dates[sell_idx]
        sell_price = self._get_close(ts_code, sell_date)
        exit_reason = "到期(盈利)" if is_profitable else "到期(亏损)"
        return sell_date, sell_price, exit_reason

    def _check_market_condition(self, date: str) -> bool:
        """检查市场环境：沪深300是否在MA20上方"""
        try:
            bench_data = self._get_daily(BENCHMARK, date)
            if bench_data is None or len(bench_data) < 20:
                return True  # 数据不足时默认允许交易
            
            # 计算MA20
            closes = bench_data['close'].values
            if len(closes) < 20:
                return True
            ma20 = np.mean(closes[-20:])
            current = closes[-1]
            
            return current >= ma20  # 大盘在MA20上方才交易
        except:
            return True  # 出错时默认允许交易

    # --- 评分（带缓存） ---

    def _get_score(self, ts_code, trade_date, sector_ranking, market_adjust=True):
        """获取评分（带 pickle 缓存），支持市场环境调整"""
        cache_file = os.path.join(CACHE_DIR, f"{ts_code}_{trade_date}.pkl")
        
        # 读取缓存（如果存在且未过期）
        result = None
        if os.path.exists(cache_file):
            cache_age = datetime.now().timestamp() - os.path.getmtime(cache_file)
            if cache_age < 86400:  # 24小时过期
                with open(cache_file, "rb") as f:
                    result = pickle.load(f)
        
        # 缓存不存在或已过期，重新计算
        if result is None:
            # 静默调用 score_stock（抑制 print）
            with contextlib.redirect_stdout(io.StringIO()):
                try:
                    result = self._score_stock(ts_code, trade_date, sector_ranking, self._weights)
                except Exception:
                    result = None
            # 缓存原始评分
            if result:
                with open(cache_file, "wb") as f:
                    pickle.dump(result, f)
        
        # 市场环境调整：大盘在MA20下方时，评分-15
        if market_adjust and result:
            try:
                bench_data = self._get_daily(BENCHMARK, trade_date)
                if bench_data is not None and len(bench_data) >= 20:
                    closes = bench_data['close'].values
                    ma20 = np.mean(closes[-20:])
                    current = closes[-1]
                    if current < ma20:
                        result['total'] = max(0, result['total'] - 15)
                        result['market_adjust'] = -15
            except:
                pass
        
        return result

    # --- 交易日历 ---

    def _get_trade_dates(self, start, end):
        self._df._init_api()
        self._df._throttle()
        df = self._df._pro.trade_cal(exchange="SSE", start_date=start, end_date=end,
                                fields="cal_date,is_open")
        if df is None or df.empty:
            return []
        df = df[df["is_open"] == 1].sort_values("cal_date")
        return df["cal_date"].tolist()

    def _get_future_date(self, current, n, trade_dates):
        try:
            idx = trade_dates.index(current)
            future_idx = idx + n
            if future_idx < len(trade_dates):
                return trade_dates[future_idx]
        except ValueError:
            pass
        return None

    # --- 行情数据 ---

    def _get_close(self, ts_code, date):
        key = ts_code
        if key not in self._daily_cache:
            df = self._df.get_daily_data(ts_code, days=200)
            if df.empty:
                return None
            self._daily_cache[key] = df.set_index("trade_date")["close"].to_dict()
        return self._daily_cache[key].get(date)

    def _get_daily(self, ts_code, end_date, days=60):
        """获取日线数据（用于市场环境判断），支持股票和指数"""
        key = f"{ts_code}_{end_date}"
        if key not in self._daily_cache:
            # 指数使用index_daily接口
            if ts_code.startswith('399') or ts_code.startswith('000'):
                self._df._init_api()
                self._df._throttle()
                df = self._df._pro.index_daily(ts_code=ts_code, end_date=end_date,
                                          limit=days+5, fields="trade_date,close")
                if df is not None and not df.empty:
                    df = df.sort_values("trade_date").reset_index(drop=True)
                    self._daily_cache[key] = df
                else:
                    return None
            else:
                # 股票使用daily接口
                df = self._df.get_daily_data(ts_code, end_date=end_date, days=days)
                if df.empty:
                    return None
                self._daily_cache[key] = df
        return self._daily_cache[key]

    def _load_benchmark(self, start, end):
        self._df._init_api()
        self._df._throttle()
        df = self._df._pro.index_daily(ts_code=BENCHMARK, start_date=start, end_date=end,
                                  fields="trade_date,close")
        if df is not None and not df.empty:
            self._benchmark_cache = df.set_index("trade_date")["close"].to_dict()

    def _get_benchmark_close(self, date):
        return self._benchmark_cache.get(date)

    def _get_atr(self, ts_code: str, date: str, period: int = 14) -> float:
        """计算ATR（平均真实波幅）作为波动率指标"""
        try:
            df = self._df.get_daily_data(ts_code, end_date=date, days=period+5)
            if df.empty or len(df) < period + 1:
                return None
            
            df = df.sort_values("trade_date").reset_index(drop=True)
            
            # 计算真实波幅 TR = max(high-low, |high-previous_close|, |low-previous_close|)
            df['prev_close'] = df['close'].shift(1)
            df['tr1'] = df['high'] - df['low']
            df['tr2'] = abs(df['high'] - df['prev_close'])
            df['tr3'] = abs(df['low'] - df['prev_close'])
            df['tr'] = df[['tr1', 'tr2', 'tr3']].max(axis=1)
            
            # 计算ATR
            atr = df['tr'].iloc[-period:].mean()
            
            # 返回ATR相对于收盘价的百分比
            current_close = df['close'].iloc[-1]
            if current_close > 0:
                return (atr / current_close) * 100
            return None
        except:
            return None

    def _get_sector_ranking_safe(self, date: str):
        try:
            return self._df.get_sector_ranking(date)
        except Exception:
            return pd.DataFrame()

    # --- 因子分析 ---

    def factor_analysis(self, trades: list) -> list:
        """单因子贡献分析：按各因子高低分组对比收益"""
        factors = ["trend", "capital", "position", "volume", "sector"]
        results = []
        valid_trades = [t for t in trades if "factor_scores" in t]
        if not valid_trades:
            return results

        for factor in factors:
            scored = [(t["factor_scores"].get(factor), t["return_pct"])
                      for t in valid_trades
                      if t["factor_scores"].get(factor) is not None
                      and not np.isnan(t["factor_scores"][factor])]
            if len(scored) < 4:
                results.append({"factor": factor, "high_count": 0,
                                "high_avg_return": 0, "low_count": 0,
                                "low_avg_return": 0, "spread": 0})
                continue

            scored.sort(key=lambda x: x[0], reverse=True)
            mid = len(scored) // 2
            high = scored[:mid]
            low = scored[mid:]
            h_avg = sum(r for _, r in high) / len(high)
            l_avg = sum(r for _, r in low) / len(low)
            results.append({
                "factor": factor,
                "high_count": len(high),
                "high_avg_return": round(h_avg, 2),
                "low_count": len(low),
                "low_avg_return": round(l_avg, 2),
                "spread": round(h_avg - l_avg, 2),
            })
        return results
