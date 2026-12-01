# -*- coding: utf-8 -*-
"""动态观察名额排序器。只决定观察资源，不生成买卖结论。"""
from __future__ import annotations

import json
import math
from typing import Dict, Mapping, Sequence


RANK_VERSION="shadow-rank-v2"  # v2: CH资金权重70%+负流惩罚+追涨惩罚加强


def _num(value, default=0.0):
    try:
        result=float(value)
        return result if math.isfinite(result) else default
    except (TypeError,ValueError):
        return default


def build_raw_features(history: Sequence[Mapping]) -> dict:
    rows=list(history)[-10:]
    if not rows:
        return {"history_days":0}
    main=[]; total=[]; pct=[]
    for r in rows:
        net=(_num(r.get("big_buy"))-_num(r.get("big_sell"))+_num(r.get("institution_buy"))-_num(r.get("institution_sell")))
        turnover=sum(_num(r.get(k)) for k in ("retail_buy","retail_sell","medium_buy","medium_sell","big_buy","big_sell","institution_buy","institution_sell"))
        main.append(net); total.append(turnover); pct.append(_num(r.get("pct_chg")))
    ratio=[n/max(t,1.0) for n,t in zip(main,total)]
    current=rows[-1]
    active_buy=_num(current.get("active_buy")); active_sell=_num(current.get("active_sell"))
    active_total=active_buy+active_sell
    previous=sum(ratio[-4:-1])/max(1,len(ratio[-4:-1]))
    return {
        "history_days":len(rows),
        "main_ratio_1d":ratio[-1],
        "main_ratio_3d":sum(ratio[-3:])/max(1,len(ratio[-3:])),
        "main_ratio_5d":sum(ratio[-5:])/max(1,len(ratio[-5:])),
        "positive_days_5d":sum(1 for x in ratio[-5:] if x>0)/max(1,len(ratio[-5:])),
        "acceleration":ratio[-1]-previous,
        "active_buy_ratio":active_buy/max(active_total,1.0) if active_total>0 else 0.5,
        "active_buy_available":active_total>0,
        "momentum_3d":sum(pct[-3:]),
        "amount":_num(current.get("amount")),
        "turnover_rate":_num(current.get("turnover_rate")),
        "missing_count":len(json.loads(current.get("missing_fields") or "[]")) if isinstance(current.get("missing_fields"),str) else len(current.get("missing_fields") or []),
    }


def _percentiles(items: Sequence[dict], key: str) -> Dict[str,float]:
    ordered=sorted(items,key=lambda x:(x["features"].get(key,0.0),x["code"]))
    n=max(1,len(ordered)-1)
    return {item["code"]:idx/n for idx,item in enumerate(ordered)}


def rank_candidates(history_by_code: Mapping[str,Sequence[Mapping]], names: Mapping[str,str], min_history_days: int=5):
    items=[]
    for code,history in history_by_code.items():
        f=build_raw_features(history)
        current=history[-1] if history else {}
        eligible=(f.get("history_days",0)>=min_history_days and f.get("missing_count",99)==0 and _num(current.get("amount"))>0)
        if eligible:
            items.append({"code":code,"name":names.get(code,current.get("name") or ""),"features":f})
    if not items:
        return []
    keys=("main_ratio_1d","main_ratio_3d","main_ratio_5d","positive_days_5d","acceleration","active_buy_ratio","amount")
    pct={key:_percentiles(items,key) for key in keys}
    weights={"main_ratio_1d":.25,"main_ratio_3d":.20,"main_ratio_5d":.10,"positive_days_5d":.15,
             "acceleration":.10,"active_buy_ratio":.10,"amount":.10}
    for item in items:
        code=item["code"]
        score=sum(weights[key]*pct[key][code] for key in weights)*100
        # CH资金为负 → 大幅降分
        main_1d=item["features"].get("main_ratio_1d",0)
        main_3d=item["features"].get("main_ratio_3d",0)
        if main_1d<0: score*=0.4  # 当日卖出→扣60%
        elif main_3d<0: score*=0.6  # 3日卖出→扣40%
        # 追涨惩罚加强
        momentum=item["features"].get("momentum_3d",0.0)
        chase_penalty=max(0.0,momentum-10.0)*0.8
        item["score"]=round(score-chase_penalty,6)
        item["reason"]={"rank_version":"shadow-rank-v2","candidate_only":True,
            "top_features":sorted(((k,round(pct[k][code],4)) for k in keys),key=lambda x:-x[1])[:3]}
    items.sort(key=lambda x:(-x["score"],x["code"]))
    for idx,item in enumerate(items,1): item["rank"]=idx
    return items
