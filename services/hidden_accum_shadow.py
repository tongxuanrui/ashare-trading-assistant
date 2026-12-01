# -*- coding: utf-8 -*-
"""隐形吸筹影子层（SHADOW）—— 只记录，不推群、不放行、不影响 v5.2/v6.2 正式门。

统计依据（2026-02-02 ~ 2026-10-27，171个交易日，PG 逐笔特征，10日前瞻，超额已去beta）：

    形态                                              样本     10日中位   超额      跑赢大盘
    全部                                              781,446   -1.69%    0.00%     50.0%
    量比(换手口径) 0~0.5x                              44,762    -1.05%    +0.35%    52.5%
    量比 >3x                                           9,548    -3.69%    -2.02%    41.3%
    放量不涨(量比>1.5 且 涨幅±1%)                      11,245    -2.34%    -0.60%    46.7%
    缩量横盘(量比<0.8 且 涨幅±1%)                     125,814    -1.40%    +0.30%    52.2%
    净主动>1% 且 跌>1%（边跌边买）                     27,439    -2.60%    -0.64%    46.5%
    净主动>1% 且 涨跌±1%（买了不涨）                   76,405    -1.30%    +0.42%    52.9%
    中小单净买>1% 且 量比<0.8 且 涨跌±1%               32,547    -0.89%    +0.53%    53.9%
    缩量 + 净主动>0 + 涨跌±1% + 换手<2%  <<< 本层规则   30,942    -0.74%    +0.64%    55.0%

核心结论：单笔大小（大单/中单/小单）对未来10日没有信息量（全部在±0.5pp噪声内），
真正有信息量的是"量能 × 价格是否被压住 × 净主动方向"。所以本层不看单笔大小，
只看三个可伪装性低的维度：总量能、价格、净主动。

纪律：
- SHADOW：只写 PG `hidden_accum_shadow_daily`，不推送、不参与任何买卖门控
- 样本期只覆盖 2026 熊市，未跨牛熊验证；牛市下"放量"档可能翻正，届时必须重跑
- 四要素全中才叫 tier=B；短缺要素一律降级，禁止把 B 说成确认

观察窗口（2026-10-28 主人确立，20个交易日）：
- 规则冻结版本 RULE_VERSION，窗口内不得改阈值；改阈值 = 新窗口重跑
- 窗口：WINDOW_START ~ WINDOW_END（2026-10-28 ~ 2026-11-24，20个交易日）
- 口径：universe=locked（固定池 pool_locked_codes），与正式 AB 同一批票
- 20日窗口只负责"捕获信号"；fwd10 要等窗口结束后再10个交易日才齐（约 2026-12-08）
- 验收门：A档 n>=30 且 10日超额中位>0 且 跑赢率>=52% 且 优于同窗口C档（对照组）
  未过门 = 该层不接正式线，降级为研究记录

用法：
    python services/hidden_accum_shadow.py                     # 扫最近交易日（池子）
    python services/hidden_accum_shadow.py --date 2026-10-27
    python services/hidden_accum_shadow.py --universe locked    # 固定池 pool_locked_codes
    python services/hidden_accum_shadow.py --universe all       # 全市场
    python services/hidden_accum_shadow.py --backfill 40       # 回补最近40个交易日
    python services/hidden_accum_shadow.py --evaluate          # 回填5/10日跟踪
    python services/hidden_accum_shadow.py --report            # 只看已落库统计
    python services/hidden_accum_shadow.py --window            # 20日观察窗口验收报告
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from datetime import date, datetime
from pathlib import Path

os.environ.setdefault("NO_PROXY", "*")
os.environ.setdefault("no_proxy", "*")

# Windows 计划任务重定向下 Python 可能回退到 cp936，统一强制 UTF-8 写日志
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

WORKSPACE = Path(__file__).resolve().parent.parent
PANEL_PATH = WORKSPACE / "data" / "cache_panel_250.csv"
PANEL_KEEP_COLS = 300

# 四要素阈值（与回测口径完全一致，改阈值必须先重跑回测）
RULE_VERSION = "ha4-v1.0-20261028"   # 窗口内冻结，改阈值必须升版本+重开窗口
WINDOW_START = "2026-10-28"
WINDOW_END = "2026-11-24"            # 第20个交易日
WINDOW_UNIVERSE = "locked"           # 固定池

VR_MAX = 0.8          # 缩量：换手 / 20日均换手
NA_MIN = 0.0          # 净主动 > 0
PCT_BAND = 1.0        # 价格不动：|涨跌| < 1%
TURN_MAX = 2.0        # 换手 < 2%
SM_RATIO_MIN = 1.0    # 附加要素：中小单净额 / 成交额 > 1%

# 否决线（沿用反散户铁律）
POS250_MAX = 70.0     # 250日分位 > 70 一律否决
RET5_MAX = 10.0       # 5日涨幅 > 10 视为追高
CHASE_PCT = 5.0       # 涨 >= 5% 且 换手 >= 5% 否决
CHASE_TURN = 5.0
MIN_AMOUNT_POOL = 1e7
MIN_AMOUNT_ALL = 3e7


def _pg():
    from core.l2_pg import connection, fetchall
    return connection, fetchall


def ensure_schema() -> None:
    connection, _ = _pg()
    with connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hidden_accum_shadow_daily (
                trade_date        date        NOT NULL,
                code              text        NOT NULL,
                universe          text        NOT NULL DEFAULT 'pool',
                stock_name        text,
                industry          text,
                close             double precision,
                pct_chg           double precision,
                turnover_rate     double precision,
                amount            double precision,
                vr20              double precision,
                net_active_amount double precision,
                net_active_ratio  double precision,
                big_net_amount    double precision,
                big_ratio         double precision,
                sm_net_amount     double precision,
                sm_net_ratio      double precision,
                pos250            double precision,
                ma20_dist         double precision,
                ret5              double precision,
                factors           integer,
                score             integer,
                tier              text,
                hit_rule          boolean,
                reasons           text,
                fwd5              double precision,
                fwd10             double precision,
                exc10             double precision,
                evaluated_at      timestamptz,
                created_at        timestamptz NOT NULL DEFAULT now(),
                PRIMARY KEY (trade_date, code, universe)
            )
            """
        )
        # 窗口冻结口径：记录规则版本 + 5日超额，便于 20 日窗口验收
        cur.execute(
            "ALTER TABLE hidden_accum_shadow_daily "
            "ADD COLUMN IF NOT EXISTS rule_version text"
        )
        cur.execute(
            "ALTER TABLE hidden_accum_shadow_daily "
            "ADD COLUMN IF NOT EXISTS exc5 double precision"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_hasd_date_tier "
            "ON hidden_accum_shadow_daily (trade_date, tier)"
        )
        cur.execute(
            "COMMENT ON TABLE hidden_accum_shadow_daily IS "
            "'隐形吸筹影子层 SHADOW：缩量+净主动正+价格不动+低换手，只记录不推送'"
        )


# ---------------------------------------------------------------- universe
def pool_codes(universe: str = "pool") -> list[str]:
    _, fetchall = _pg()
    codes: set[str] = set()
    if universe == "locked":
        # 固定池：只取 pool_locked_codes（与正式 AB 同一口径）
        sources = ("SELECT code FROM pool_locked_codes WHERE enabled IS TRUE",)
    else:
        sources = (
            "SELECT code FROM watchlist WHERE is_active IS TRUE",
            "SELECT code FROM pool_locked_codes WHERE enabled IS TRUE",
            "SELECT code FROM current_positions",
            "SELECT code FROM current_holdings",
        )
    for sql in sources:
        try:
            for row in fetchall(sql, ()):
                code = bare(row[0])
                if code:
                    codes.add(code)
        except Exception:
            continue
    return sorted(codes)


def bare(value) -> str:
    if value is None:
        return ""
    text = str(value).strip().upper()
    for suffix in (".SH", ".SZ", ".BJ"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    return text if len(text) == 6 and text.isdigit() else ""


def to_ts_code(code: str) -> str:
    if code.startswith(("6", "9")):
        return code + ".SH"
    if code.startswith(("0", "3")):
        return code + ".SZ"
    if code.startswith(("4", "8")):
        return code + ".BJ"
    return code + ".SH"


# ---------------------------------------------------------------- panel
def _pro():
    import tushare as ts
    from core.local_secrets import user_environment

    token = user_environment("TUSHARE_TOKEN") or user_environment("TS_TOKEN")
    if not token:
        raise RuntimeError("TUSHARE_TOKEN 缺失，无法获取价格面板")
    return ts.pro_api(token)


def load_panel(target_date: str | None = None, refresh: bool = True):
    """读取本地收盘价面板；缺失的交易日按日补抓（每天1次调用）。"""
    import pandas as pd

    if not PANEL_PATH.exists():
        raise RuntimeError(f"价格面板不存在：{PANEL_PATH}（先跑 diagnostics 里的面板构建）")
    panel = pd.read_csv(PANEL_PATH, index_col=0)
    panel.columns = [str(c).replace("-", "") for c in panel.columns]

    if refresh and target_date:
        target = str(target_date).replace("-", "")
        last = max(panel.columns) if len(panel.columns) else ""
        if target > last:
            pro = _pro()
            cal = pro.trade_cal(exchange="SSE", start_date=last, end_date=target, is_open="1")
            todo = [d for d in sorted(cal["cal_date"].tolist()) if d > last]
            added = 0
            for day in todo:
                try:
                    frame = pro.daily(trade_date=day, fields="ts_code,trade_date,close")
                except Exception:
                    continue
                if frame is None or frame.empty:
                    continue
                panel[day] = frame.set_index("ts_code")["close"]
                added += 1
            if added:
                panel = panel[sorted(panel.columns)[-PANEL_KEEP_COLS:]]
                panel.to_csv(PANEL_PATH, encoding="utf-8")
                print(f"[panel] 补抓 {added} 个交易日，现有 {panel.shape[1]} 列")
    return panel


def market_median_forward(panel, date_idx: dict, day: str, horizon: int) -> float:
    import numpy as np

    j = date_idx.get(day)
    cols = list(panel.columns)
    if j is None or j + horizon >= len(cols):
        return float("nan")
    p0 = panel.iloc[:, j].values.astype(float)
    p1 = panel.iloc[:, j + horizon].values.astype(float)
    ok = np.isfinite(p0) & np.isfinite(p1) & (p0 > 0)
    if ok.sum() < 100:
        return float("nan")
    ret = (p1[ok] / p0[ok] - 1) * 100
    return float(np.median(ret))


# ---------------------------------------------------------------- features
def load_features(trade_date: str, codes: list[str] | None) -> list[dict]:
    connection, _ = _pg()
    # 同一(日期,代码)在部分历史日会有 POOL / FULL_MARKET 两套特征行，
    # 必须先取一条（优先 official + COMPLETE），否则批量插入会触发
    # "ON CONFLICT DO UPDATE command cannot affect row a second time"。
    sql = """
        SELECT DISTINCT ON (f.code)
               f.trade_date, f.code, f.stock_name, f.total_turnover, f.net_active_amount,
               f.big_net_300k, f.pct_chg, f.turnover_rate,
               f.small_buy_amount, f.small_sell_amount,
               f.medium_buy_amount, f.medium_sell_amount
          FROM stock_l2_daily_features f
         WHERE f.trade_date = %s AND f.total_turnover > 0
    """
    params: list = [trade_date]
    if codes:
        sql += " AND f.code = ANY(%s)"
        params.append(list(codes))
    sql += (" ORDER BY f.code, f.is_official DESC NULLS LAST,"
            " (f.completeness_status = 'COMPLETE') DESC NULLS LAST, f.calculated_at DESC")
    with connection() as conn:
        cur = conn.cursor()
        cur.execute(sql, tuple(params))
        rows = cur.fetchall()
    out = []
    for r in rows:
        out.append(
            dict(
                trade_date=str(r[0]),
                code=bare(r[1]),
                stock_name=r[2],
                amount=float(r[3] or 0),
                net_active=float(r[4] or 0),
                big_net=float(r[5] or 0),
                pct=float(r[6] or 0),
                turn=float(r[7] or 0),
                sm_net=(float(r[8] or 0) - float(r[9] or 0))
                + (float(r[10] or 0) - float(r[11] or 0)),
            )
        )
    return out


def turnover_history(codes: list[str], trade_date: str, lookback: int = 25) -> dict:
    """取每只票最近 lookback 个交易日的换手率，用于算 20日量比。"""
    connection, _ = _pg()
    with connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT code, trade_date, turnover_rate
              FROM stock_l2_daily_features
             WHERE trade_date <= %s AND code = ANY(%s)
             ORDER BY code, trade_date
            """,
            (trade_date, list(codes)),
        )
        rows = cur.fetchall()
    hist: dict[str, list[float]] = {}
    for code, _day, turn in rows:
        key = bare(code)
        if not key:
            continue
        hist.setdefault(key, []).append(float(turn or 0))
    return {k: v[-lookback:] for k, v in hist.items()}


def industry_map(codes: list[str]) -> dict:
    try:
        pro = _pro()
        frame = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name,industry")
        lookup = {}
        for r in frame.itertuples():
            code = bare(r.ts_code)
            if code:
                lookup[code] = (r.name, r.industry)
        return {c: lookup.get(c, (None, None)) for c in codes}
    except Exception:
        return {c: (None, None) for c in codes}


def score_row(feat: dict, hist: list[float], panel_row, date_idx: dict, day: str) -> dict:
    import numpy as np

    turn = feat["turn"]
    vr = float("nan")
    if len(hist) >= 10:
        base = [t for t in hist[:-1] if t > 0]
        if len(base) >= 10:
            mean20 = float(np.mean(base[-20:]))
            if mean20 > 0:
                vr = turn / mean20

    pos250 = ma20_dist = ret5 = float("nan")
    if panel_row is not None:
        j = date_idx.get(day)
        series = panel_row[: j + 1] if j is not None else panel_row
        series = series[np.isfinite(series)]
        if len(series) >= 60:
            px = float(series[-1])
            if px > 0:
                window = series[-250:]
                pos250 = float((window < px).mean() * 100)
                ma20 = float(np.mean(series[-20:]))
                ma20_dist = (px / ma20 - 1) * 100 if ma20 > 0 else float("nan")
                if len(series) > 5:
                    ret5 = (px / float(series[-6]) - 1) * 100

    f1 = bool(vr == vr and vr < VR_MAX)
    f2 = feat["net_active"] > NA_MIN
    f3 = abs(feat["pct"]) < PCT_BAND
    f4 = turn < TURN_MAX
    sm_ratio = feat["sm_net"] / feat["amount"] * 100 if feat["amount"] > 0 else float("nan")
    f5 = bool(sm_ratio == sm_ratio and sm_ratio > SM_RATIO_MIN)

    factors = sum([f1, f2, f3, f4, f5])
    hit_rule = f1 and f2 and f3 and f4
    if hit_rule and f5:
        tier = "A"
    elif hit_rule:
        tier = "B"
    elif factors >= 3:
        tier = "C"
    else:
        tier = "D"

    tags = []
    tags.append(f"缩量{'✓' if f1 else '✗'}({vr:.2f}x)" if vr == vr else "缩量✗(无历史)")
    tags.append(f"净主动{'✓' if f2 else '✗'}({feat['net_active'] / 1e4:+.0f}万)")
    tags.append(f"价不动{'✓' if f3 else '✗'}({feat['pct']:+.2f}%)")
    tags.append(f"低换手{'✓' if f4 else '✗'}({turn:.2f}%)")
    tags.append(f"中小单净买{'✓' if f5 else '✗'}({sm_ratio:+.2f}%)" if sm_ratio == sm_ratio else "中小单净买✗")

    reasons = list(tags)
    if pos250 == pos250 and pos250 > POS250_MAX:
        reasons.append(f"否决:250日分位{pos250:.0f}%>70")
    if ret5 == ret5 and ret5 > RET5_MAX:
        reasons.append(f"否决:5日涨{ret5:+.1f}%>10%追高")
    if feat["pct"] >= CHASE_PCT and turn >= CHASE_TURN:
        reasons.append("否决:涨≥5%且换手≥5%")

    return dict(
        vr20=vr,
        net_active_ratio=(feat["net_active"] / feat["amount"] * 100) if feat["amount"] > 0 else float("nan"),
        big_ratio=(feat["big_net"] / feat["amount"] * 100) if feat["amount"] > 0 else float("nan"),
        sm_net_ratio=sm_ratio,
        pos250=pos250,
        ma20_dist=ma20_dist,
        ret5=ret5,
        factors=factors,
        score=factors,
        tier=tier,
        hit_rule=hit_rule,
        reasons=" | ".join(reasons),
    )


def is_vetoed(row: dict, feat: dict, min_amount: float) -> bool:
    if feat["amount"] < min_amount:
        return True
    name = (row.get("stock_name") or "")
    if "ST" in name.upper() or "退" in name:
        return True
    pos = row["pos250"]
    if pos == pos and pos > POS250_MAX:
        return True
    ret5 = row["ret5"]
    if ret5 == ret5 and ret5 > RET5_MAX:
        return True
    if feat["pct"] >= CHASE_PCT and feat["turn"] >= CHASE_TURN:
        return True
    return False


# ---------------------------------------------------------------- scan
def scan_once(trade_date: str | None = None, universe: str = "pool",
              min_amount: float | None = None, persist: bool = True) -> list[dict]:
    import numpy as np

    ensure_schema()
    connection, fetchall = _pg()

    if not trade_date:
        row = fetchall("SELECT max(trade_date) FROM stock_l2_daily_features", ())
        trade_date = str(row[0][0])
    trade_date = str(trade_date).replace("/", "-")
    if len(trade_date) == 8:
        trade_date = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:8]}"
    day = trade_date.replace("-", "")

    codes = None if universe == "all" else pool_codes(universe)
    feats = load_features(trade_date, codes)
    if not feats:
        print(f"[scan] {trade_date} 无 L2 特征数据，退出")
        return []
    all_codes = [f["code"] for f in feats]
    hist = turnover_history(all_codes, trade_date)
    ind = industry_map(all_codes)
    panel = load_panel(trade_date)
    date_idx = {c: i for i, c in enumerate(panel.columns)}
    if min_amount is None:
        min_amount = MIN_AMOUNT_ALL if universe == "all" else MIN_AMOUNT_POOL

    results = []
    for feat in feats:
        ts = to_ts_code(feat["code"])
        prow = panel.loc[ts].values.astype(float) if ts in panel.index else None
        row = score_row(feat, hist.get(feat["code"], []), prow, date_idx, day)
        row.update(feat)
        name, industry = ind.get(feat["code"], (None, None))
        row["stock_name"] = feat.get("stock_name") or name
        row["industry"] = industry
        row["universe"] = universe
        row["close"] = None
        j = date_idx.get(day)
        if prow is not None and j is not None and j < len(prow) and prow[j] == prow[j]:
            row["close"] = float(prow[j])
        row["vetoed"] = is_vetoed(row, feat, min_amount)
        results.append(row)

    kept = [r for r in results if not r["vetoed"] and r["tier"] in ("A", "B", "C")]
    kept.sort(key=lambda r: ({"A": 0, "B": 1, "C": 2}[r["tier"]], -r["factors"],
                             -(r["net_active"] or 0)))

    if persist and kept:
        with connection() as conn:
            cur = conn.cursor()
            from psycopg2.extras import execute_values

            payload = [
                (
                    trade_date, r["code"], universe, r["stock_name"], r["industry"],
                    r["close"], r["pct"], r["turn"], r["amount"], r["vr20"],
                    r["net_active"], r["net_active_ratio"], r["big_net"], r["big_ratio"],
                    r["sm_net"], r["sm_net_ratio"], r["pos250"], r["ma20_dist"], r["ret5"],
                    r["factors"], r["score"], r["tier"], r["hit_rule"], r["reasons"],
                    RULE_VERSION,
                )
                for r in kept
            ]
            execute_values(
                cur,
                """
                INSERT INTO hidden_accum_shadow_daily (
                    trade_date, code, universe, stock_name, industry, close, pct_chg,
                    turnover_rate, amount, vr20, net_active_amount, net_active_ratio,
                    big_net_amount, big_ratio, sm_net_amount, sm_net_ratio, pos250,
                    ma20_dist, ret5, factors, score, tier, hit_rule, reasons, rule_version
                ) VALUES %s
                ON CONFLICT (trade_date, code, universe) DO UPDATE SET
                    pct_chg = EXCLUDED.pct_chg,
                    turnover_rate = EXCLUDED.turnover_rate,
                    vr20 = EXCLUDED.vr20,
                    net_active_amount = EXCLUDED.net_active_amount,
                    net_active_ratio = EXCLUDED.net_active_ratio,
                    big_ratio = EXCLUDED.big_ratio,
                    sm_net_ratio = EXCLUDED.sm_net_ratio,
                    pos250 = EXCLUDED.pos250,
                    ma20_dist = EXCLUDED.ma20_dist,
                    ret5 = EXCLUDED.ret5,
                    factors = EXCLUDED.factors,
                    score = EXCLUDED.score,
                    tier = EXCLUDED.tier,
                    hit_rule = EXCLUDED.hit_rule,
                    reasons = EXCLUDED.reasons,
                    close = EXCLUDED.close,
                    rule_version = EXCLUDED.rule_version
                """,
                payload,
            )
    print(f"[scan] {trade_date} universe={universe} 扫描 {len(results)} 只 → 入层 {len(kept)} 只"
          f"（A {sum(1 for r in kept if r['tier'] == 'A')} /"
          f" B {sum(1 for r in kept if r['tier'] == 'B')} /"
          f" C {sum(1 for r in kept if r['tier'] == 'C')}）")
    return kept


# ---------------------------------------------------------------- evaluate
def evaluate(horizons: tuple[int, ...] = (5, 10)) -> int:
    import numpy as np

    connection, fetchall = _pg()
    rows = fetchall(
        """
        SELECT trade_date, code, universe FROM hidden_accum_shadow_daily
         WHERE fwd10 IS NULL OR exc5 IS NULL OR evaluated_at IS NULL
         ORDER BY trade_date
        """,
        (),
    )
    if not rows:
        print("[eval] 无需回填")
        return 0
    panel = load_panel(refresh=False)
    date_idx = {c: i for i, c in enumerate(panel.columns)}
    cache: dict[str, float] = {}
    updates = []
    for trade_date, code, universe in rows:
        day = str(trade_date).replace("-", "")
        j = date_idx.get(day)
        ts = to_ts_code(bare(code))
        if j is None or ts not in panel.index:
            continue
        series = panel.loc[ts].values.astype(float)
        p0 = series[j] if j < len(series) else float("nan")
        if not (p0 == p0 and p0 > 0):
            continue
        fwd = {}
        for h in horizons:
            if j + h < len(series) and series[j + h] == series[j + h]:
                fwd[h] = (series[j + h] / p0 - 1) * 100
        if 10 not in fwd and 5 not in fwd:
            continue
        exc = exc5 = float("nan")
        if 10 in fwd:
            if day not in cache:
                cache[day] = market_median_forward(panel, date_idx, day, 10)
            mkt = cache[day]
            exc = fwd[10] - mkt if mkt == mkt else float("nan")
        if 5 in fwd:
            if (day, 5) not in cache:
                cache[(day, 5)] = market_median_forward(panel, date_idx, day, 5)
            mkt5 = cache[(day, 5)]
            exc5 = fwd[5] - mkt5 if mkt5 == mkt5 else float("nan")

        def _clean(value):
            # numpy 标量 psycopg2 不认识，必须转成原生 float / None
            if value is None:
                return None
            number = float(value)
            return None if number != number else number

        updates.append((_clean(fwd.get(5)), _clean(fwd.get(10)), _clean(exc5), _clean(exc),
                        trade_date, bare(code), universe))
    if not updates:
        print("[eval] 尚无足够前向数据")
        return 0
    with connection() as conn:
        cur = conn.cursor()
        from psycopg2.extras import execute_values

        execute_values(
            cur,
            """
            UPDATE hidden_accum_shadow_daily AS t
               SET fwd5 = COALESCE(v.fwd5::double precision, t.fwd5),
                   fwd10 = COALESCE(v.fwd10::double precision, t.fwd10),
                   exc5 = COALESCE(v.exc5::double precision, t.exc5),
                   exc10 = COALESCE(v.exc10::double precision, t.exc10),
                   evaluated_at = now()
              FROM (VALUES %s) AS v(fwd5, fwd10, exc5, exc10, trade_date, code, universe)
             WHERE t.trade_date = v.trade_date::date
               AND t.code = v.code
               AND t.universe = v.universe
            """,
            updates,
        )
    print(f"[eval] 回填 {len(updates)} 行")
    return len(updates)


def backfill(days: int = 40, universe: str = "pool") -> int:
    _, fetchall = _pg()
    rows = fetchall(
        "SELECT DISTINCT trade_date FROM stock_l2_daily_features "
        "ORDER BY trade_date DESC LIMIT %s", (days,)
    )
    total = 0
    for (d,) in sorted(rows):
        kept = scan_once(str(d), universe=universe, persist=True)
        total += len(kept)
    return total


def report(days: int = 30) -> None:
    _, fetchall = _pg()
    print("\n=== 影子层近 %d 日入层数量 ===" % days)
    rows = fetchall(
        """
        SELECT trade_date, tier, count(*) FROM hidden_accum_shadow_daily
         WHERE trade_date >= (CURRENT_DATE - INTERVAL '%s day')
         GROUP BY trade_date, tier ORDER BY trade_date DESC, tier
        """ % int(days), ()
    )
    for d, tier, n in rows:
        print("  %s  %-3s %d" % (d, tier, n))

    print("\n=== 已回填样本表现（10日，超额已去beta）===")
    rows = fetchall(
        """
        SELECT tier, count(*) AS n,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY fwd10) AS med_fwd,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY exc10) AS med_exc,
               avg(CASE WHEN exc10 > 0 THEN 1.0 ELSE 0.0 END) * 100 AS win,
               avg(CASE WHEN fwd10 > 0 THEN 1.0 ELSE 0.0 END) * 100 AS abs_win
          FROM hidden_accum_shadow_daily
         WHERE fwd10 IS NOT NULL
         GROUP BY tier ORDER BY tier
        """, ()
    )
    if not rows:
        print("  暂无已回填样本")
    for tier, n, med_fwd, med_exc, win, abs_win in rows:
        print("  %-3s n=%-5d 10日中位 %+6.2f%%  超额 %+6.2f%%  绝对胜率 %5.1f%%  跑赢 %5.1f%%"
              % (tier, n, med_fwd or 0, med_exc or 0, abs_win or 0, win or 0))

    print("\n=== 最近一层入层明细 ===")
    rows = fetchall(
        """
        SELECT trade_date, code, stock_name, tier, factors, pct_chg, turnover_rate, vr20,
               net_active_amount, sm_net_ratio, pos250, reasons
          FROM hidden_accum_shadow_daily
         WHERE trade_date = (SELECT max(trade_date) FROM hidden_accum_shadow_daily)
         ORDER BY tier, factors DESC, net_active_amount DESC LIMIT 30
        """, ()
    )
    for (d, code, name, tier, factors, pct, turn, vr, na, smr, pos, reasons) in rows:
        print("  %s %-3s %-7s %-8s %d/5 涨%+.2f%% 换手%.2f%% 量比%.2f 净主动%+.0f万 中小%+.2f%% 分位%.0f%%"
              % (d, tier, code, (name or "")[:6], factors, pct or 0, turn or 0,
                 vr or 0, (na or 0) / 1e4, smr or 0, pos or 0))
        print("        %s" % reasons)


def window_report(start: str = WINDOW_START, end: str = WINDOW_END) -> dict:
    """20 个交易日观察窗口验收（固定池、规则版本冻结）。

    只读统计，不改任何生产规则；未过验收门就明确写“不接正式线”。
    """
    _, fetchall = _pg()

    # 窗口内实际有 L2 特征的日子（漏数据的天会被如实暴露，而不是隐藏）
    days = [str(r[0]) for r in fetchall(
        "SELECT DISTINCT trade_date FROM stock_l2_daily_features "
        "WHERE trade_date BETWEEN %s AND %s ORDER BY 1", (start, end)
    )]

    rows = fetchall(
        """
        SELECT tier,
               count(*) AS n,
               count(*) FILTER (WHERE fwd5  IS NOT NULL) AS n5,
               count(*) FILTER (WHERE fwd10 IS NOT NULL) AS n10,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY fwd5)  AS med_fwd5,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY exc5)  AS med_exc5,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY fwd10) AS med_fwd10,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY exc10) AS med_exc10,
               avg(CASE WHEN exc5  > 0 THEN 1.0 ELSE 0.0 END) * 100 AS beat5,
               avg(CASE WHEN exc10 > 0 THEN 1.0 ELSE 0.0 END) * 100 AS beat10,
               avg(CASE WHEN fwd10 > 0 THEN 1.0 ELSE 0.0 END) * 100 AS abs_win10
          FROM hidden_accum_shadow_daily
         WHERE universe = %s AND trade_date BETWEEN %s AND %s
           AND rule_version = %s
         GROUP BY tier ORDER BY tier
        """,
        (WINDOW_UNIVERSE, start, end, RULE_VERSION),
    )

    by_day = fetchall(
        "SELECT trade_date, count(*) FILTER (WHERE tier='A'), count(*) "
        "FROM hidden_accum_shadow_daily "
        "WHERE universe=%s AND trade_date BETWEEN %s AND %s AND rule_version=%s "
        "GROUP BY 1 ORDER BY 1",
        (WINDOW_UNIVERSE, start, end, RULE_VERSION),
    )

    stats = {}
    for r in rows:
        stats[r[0]] = dict(n=r[1], n5=r[2], n10=r[3], med_fwd5=r[4], med_exc5=r[5],
                           med_fwd10=r[6], med_exc10=r[7], beat5=r[8], beat10=r[9],
                           abs_win10=r[10])

    a = stats.get("A", {})
    c = stats.get("C", {})
    n10 = a.get("n10") or 0
    med_exc10 = a.get("med_exc10")
    beat10 = a.get("beat10")
    passed = bool(
        n10 >= 30 and med_exc10 is not None and med_exc10 > 0
        and beat10 is not None and beat10 >= 52.0
        and (c.get("med_exc10") is None or (med_exc10 or 0) > c["med_exc10"])
    )

    print("\n=== 隐形吸筹 20 日观察窗口（SHADOW，不接正式线）===")
    print(f"窗口 {start} ~ {end}  固定池 universe={WINDOW_UNIVERSE}  规则 {RULE_VERSION}")
    print(f"有特征交易日 {len(days)}/20：{', '.join(d[-5:] for d in days) if days else '无'}")
    print("日度入层（A档/合计）：" + ("  ".join(f"{str(d)[5:]}:{a_n or 0}/{t}" for d, a_n, t in by_day) or "无"))
    if not stats:
        print("窗口内暂无落库记录（今晚 21:40 后开始累积）")
    for tier in ("A", "B", "C"):
        s = stats.get(tier)
        if not s:
            continue
        print(f"\n{tier} 档  n={s['n']}  已评估5日={s['n5']} 10日={s['n10']}")
        if s["n10"]:
            print("   10日 中位%+.2f%%  超额中位%+.2f%%  跑赢大盘%.1f%%  绝对胜率%.1f%%"
                  % (s["med_fwd10"] or 0, s["med_exc10"] or 0, s["beat10"] or 0, s["abs_win10"] or 0))
        if s["n5"]:
            print("    5日 中位%+.2f%%  超额中位%+.2f%%  跑赢大盘%.1f%%"
                  % (s["med_fwd5"] or 0, s["med_exc5"] or 0, s["beat5"] or 0))
    print("\n验收门：A档 n10>=30 且 10日超额中位>0 且 跑赢率>=52% 且 优于同窗口C档")
    print("结论：" + ("通过 → 可提请接入正式线（仍需主人拍板）" if passed
                     else "未通过/样本不足 → 保持 SHADOW，不接正式线"))
    return dict(window=(start, end), days=len(days), stats=stats, passed=passed)


def main() -> int:
    ap = argparse.ArgumentParser(description="隐形吸筹影子层（SHADOW，只记录不推送）")
    ap.add_argument("--date", help="交易日 YYYY-MM-DD，默认最近有特征的日期")
    ap.add_argument("--universe", choices=("pool", "locked", "all"), default="pool")
    ap.add_argument("--backfill", type=int, default=0, help="回补最近N个交易日")
    ap.add_argument("--evaluate", action="store_true", help="回填5/10日前向收益")
    ap.add_argument("--report", action="store_true", help="打印已落库统计")
    ap.add_argument("--window", action="store_true", help="20日观察窗口验收报告")
    ap.add_argument("--window-start", default=WINDOW_START)
    ap.add_argument("--window-end", default=WINDOW_END)
    ap.add_argument("--no-persist", action="store_true", help="只算不落库")
    args = ap.parse_args()

    if args.backfill:
        n = backfill(args.backfill, args.universe)
        print(f"[backfill] 共入层 {n} 行")
    if args.date or not (args.backfill or args.evaluate or args.report or args.window):
        scan_once(args.date, args.universe, persist=not args.no_persist)
    if args.evaluate:
        evaluate()
    if args.report:
        report()
    if args.window:
        window_report(args.window_start, args.window_end)
    return 0


if __name__ == "__main__":
    sys.exit(main())
