# -*- coding: utf-8 -*-
"""
数据源适配层 —— 把"游资需要的全市场数据"抽象成统一接口。

接口（任何数据源都要实现）：
  get_limit_up_list(date)  -> [{code,name,board_num,seal_amount,first_time,open_times,pct_chg,theme}]
  get_daily_pct(codes,date)-> {code: pct_chg}        # 算赚钱效应用
  get_lhb(date)            -> [{code,name,seat_name,buy,sell,net}]
  get_market_anomaly()     -> [{code,name,speed,vol_ratio}]   # 盘中异动(需实时源,当前留桩)

设计：tushare 优先；无 token / 无网络 → 优雅降级返回空 + 警告，骨架照样跑通。
"""
import logging
from youzi.config import TUSHARE_TOKEN, DATA_SOURCE

logger = logging.getLogger('youzi.data.sources')


def _norm(date: str) -> str:
    """'2026-06-10' / '20260610' → '20260610'（tushare 格式）。"""
    return (date or '').replace('-', '')


class TushareSource:
    """tushare 全市场数据源。需要 TUSHARE_TOKEN。"""

    def __init__(self):
        self._pro = None

    @property
    def pro(self):
        if self._pro is None:
            import tushare as ts          # 延迟导入，未装 tushare 也不影响 import
            ts.set_token(TUSHARE_TOKEN)
            self._pro = ts.pro_api()
        return self._pro

    def get_limit_up_list(self, date: str):
        d = _norm(date)
        try:
            # limit_list_d: 涨跌停列表。limit_type='U' 涨停
            df = self.pro.limit_list_d(trade_date=d, limit_type='U')
        except Exception as e:
            logger.warning(f"limit_list_d 失败 {d}: {e}")
            return []
        out = []
        for _, r in df.iterrows():
            out.append({
                'code': str(r.get('ts_code', ''))[:6],
                'name': r.get('name'),
                'board_num': int(r.get('limit_times') or 1),    # 连板数
                'seal_amount': float(r.get('fd_amount') or 0),   # 封单金额
                'first_time': r.get('first_time'),
                'open_times': int(r.get('open_times') or 0),
                'pct_chg': float(r.get('pct_chg') or 0),
                'theme': r.get('industry') or '',
            })
        return out

    def get_daily_pct(self, codes, date: str):
        d = _norm(date)
        res = {}
        try:
            df = self.pro.daily(trade_date=d)
        except Exception as e:
            logger.warning(f"daily 失败 {d}: {e}")
            return res
        want = set(codes)
        for _, r in df.iterrows():
            c = str(r.get('ts_code', ''))[:6]
            if c in want:
                res[c] = float(r.get('pct_chg') or 0)
        return res

    def get_lhb(self, date: str):
        d = _norm(date)
        try:
            df = self.pro.top_inst(trade_date=d)   # 龙虎榜每股营业部明细
        except Exception as e:
            logger.warning(f"top_inst 失败 {d}: {e}")
            return []
        out = []
        for _, r in df.iterrows():
            buy = float(r.get('buy') or 0)
            sell = float(r.get('sell') or 0)
            out.append({
                'code': str(r.get('ts_code', ''))[:6],
                'name': r.get('name') if 'name' in r else '',
                'seat_name': r.get('exalter') or '',   # 营业部名称
                'buy': buy, 'sell': sell, 'net': buy - sell,
            })
        return out

    def get_market_anomaly(self):
        # TODO(Phase1): 盘中涨速/量比需实时源。tushare 无毫秒级异动，
        #   可接 rt_k 轮询全市场涨速，或问财。当前留桩。
        logger.info("get_market_anomaly 待接入实时源（Phase1）")
        return []

    def get_zhaban_count(self, date: str) -> int:
        """真·炸板数（limit_type='Z'），用于算真实炸板率。"""
        d = _norm(date)
        try:
            return len(self.pro.limit_list_d(trade_date=d, limit_type='Z'))
        except Exception as e:
            logger.warning(f"limit_list_d Z 失败 {d}: {e}")
            return 0


class NullSource:
    """降级空源：无 token/无网络时使用，保证骨架不崩。"""
    def get_limit_up_list(self, date): logger.warning("无数据源：get_limit_up_list 返回空"); return []
    def get_daily_pct(self, codes, date): return {}
    def get_lhb(self, date): return []
    def get_market_anomaly(self): return []
    def get_zhaban_count(self, date): return 0


_src = None

def get_source():
    """工厂：按配置选数据源；tushare 无 token 自动降级。"""
    global _src
    if _src is not None:
        return _src
    if DATA_SOURCE == 'tushare' and TUSHARE_TOKEN:
        _src = TushareSource()
    else:
        if DATA_SOURCE == 'tushare':
            logger.warning("TUSHARE_TOKEN 未配置 → 降级为空源。请在 .env 填 TUSHARE_TOKEN。")
        _src = NullSource()
    return _src
