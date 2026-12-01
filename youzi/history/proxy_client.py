# -*- coding: utf-8 -*-
"""
youzi 自用 tushare 代理客户端 —— 不做任何列类型魔改。

为什么不用 core/tushare_proxy.ProxyPro：它把列名含 date/time 的列统一
pd.to_datetime(format='%Y%m%d')，会把 limit_times(连板数)/open_times(开板次数)/
first_time(HH:MM:SS) 全部毁成 NaT。core 禁改，故在此独立实现（复用其密钥配置）。
"""
import requests
import pandas as pd

try:
    from core.tushare_proxy import API_KEY, BASE          # 只读复用配置
except Exception:
    API_KEY = ''
    BASE = 'https://realtime-news.top/api/quant/tushare_proxy'

try:
    import orjson as _json
except ImportError:
    import json as _json

_session = requests.Session()


def call(api_name: str, fields: str = '', **params) -> pd.DataFrame:
    payload = {"api_name": api_name, "params": params, "fields": fields}
    resp = _session.post(BASE, json=payload, params={"api_key": API_KEY}, timeout=60)
    if resp.status_code != 200:
        raise RuntimeError(f"[{api_name}] HTTP {resp.status_code}: {resp.text[:120]}")
    data = _json.loads(resp.content)
    if 'data' in data and 'columns' in data:
        return pd.DataFrame(data=data['data'], columns=data['columns'])
    return pd.DataFrame()
