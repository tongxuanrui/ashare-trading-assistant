"""Independent-date replay of Tushare breadth/index market regimes."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean

from core.l2_pg import fetchall_dict
from core.market_hierarchy import classify_market
from services.market_hierarchy_replay import atomic_json, compounded, summarize

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT / "data" / "market_hierarchy" / "market_regime_replay.json"


def run() -> dict:
    breadth=fetchall_dict("SELECT * FROM market_breadth_daily ORDER BY trade_date")
    indices=fetchall_dict("SELECT trade_date,ts_code,close,pct_chg FROM market_index_daily ORDER BY trade_date,ts_code")
    by_date=defaultdict(list)
    for row in indices: by_date[row["trade_date"]].append(row)
    dates=[row["trade_date"] for row in breadth if len(by_date[row["trade_date"]])>=3]
    breadth_by_date={row["trade_date"]:row for row in breadth}
    index_close={(row["ts_code"],row["trade_date"]):float(row["close"]) for row in indices}
    history=[]; signals=defaultdict(lambda:defaultdict(list)); signal_dates=defaultdict(lambda:defaultdict(set))
    benchmark=defaultdict(list); benchmark_dates=defaultdict(set)
    for offset,day in enumerate(dates):
        row=dict(breadth_by_date[day]); values=by_date[day]
        row["positive_flow_ratio"]=.5; row["net_active_ratio"]=0; row["big_net_ratio"]=0
        row["index_equal_pct"]=mean(float(item["pct_chg"] or 0) for item in values)
        if offset>=5:
            prior=dates[offset-5]
            returns=[]
            for item in values:
                before=index_close.get((item["ts_code"],prior))
                if before: returns.append((float(item["close"])/before-1)*100)
            row["index_equal_return_5d"]=mean(returns) if returns else 0
        else: row["index_equal_return_5d"]=0
        if offset>=19:
            above=[]
            for item in values:
                closes=[index_close.get((item["ts_code"],d)) for d in dates[offset-19:offset+1]]
                if all(value is not None for value in closes):
                    above.append(float(item["close"])>=mean(closes))
            row["index_above_ma20_ratio"]=sum(above)/len(above) if above else .5
        else: row["index_above_ma20_ratio"]=.5
        history.append(row)
        if len(history)<7: continue
        state=classify_market(history[-7:])["regime"]
        for horizon in (1,3,5):
            future=dates[offset+1:offset+horizon+1]
            if len(future)!=horizon: continue
            daily=[]
            for future_day in future:
                daily.append(mean(float(item["pct_chg"] or 0) for item in by_date[future_day]))
            value=compounded(daily)
            signals[state][horizon].append(value);signal_dates[state][horizon].add(day)
            benchmark[horizon].append(value);benchmark_dates[horizon].add(day)
    result={
        "generated_at":datetime.now().astimezone().isoformat(),
        "independent_dates":len(dates),
        "benchmark":{str(h):{**summarize(vals),"independent_dates":len(benchmark_dates[h])}
                     for h,vals in sorted(benchmark.items())},
        "regimes":{
            key:{str(h):{**summarize(vals),"independent_dates":len(signal_dates[key][h])}
                 for h,vals in sorted(horizons.items())}
            for key,horizons in sorted(signals.items())
        },
        "note":"Tushare breadth/index regime replay; CH L2 is a separate recent-period confirmation",
    }
    atomic_json(OUTPUT,result);return result


if __name__=="__main__":
    print(json.dumps(run(),ensure_ascii=False,default=str))
