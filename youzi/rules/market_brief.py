# -*- coding: utf-8 -*-
"""每日早间市场周期播报 —— 盘前一条: 大盘上行/下行周期 + 情绪 + 共振 → 今日基调 + v6.2 能不能做。

A股是情绪市: 用 情绪周期(emotion_cycle_daily) + 全市场广度(daily_bars 涨跌家数) + 主题共振 判周期,
不依赖指数点位(tushare代理取不到指数)。盘前(~8:30)跑, 基于"昨收"数据为今日定调。
只读 youzi.db, 不碰 core/实盘。
用法:
  python -m youzi.rules.market_brief [日期] [--no-push]
"""
import sys
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')   # 计划任务重定向时防 gbk 崩(emoji/中文)
except Exception:
    pass
from datetime import datetime

from youzi.db import get_conn

# 情绪阶段 → 周期方向分(A股情绪周期=最强上行/下行信号)
_STAGE_SCORE = {'启动': 2, '发酵': 2, '高潮': 1, '震荡': 0, '退潮': -2, '冰点': -2}


def _latest_cycle(conn, date):
    return conn.execute(
        "SELECT trade_date,stage,limit_up_count,limit_down_count,max_height,promotion_rate,break_rate,money_effect "
        "FROM emotion_cycle_daily WHERE trade_date<=? ORDER BY trade_date DESC LIMIT 1", (date,)).fetchone()


def _recent_stages(conn, date, n=5):
    rows = conn.execute(
        "SELECT stage FROM emotion_cycle_daily WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?",
        (date, n)).fetchall()
    return [r[0] or '?' for r in reversed(rows)]


def _breadth(conn, date):
    """全市场广度(截至date收盘): 上涨/下跌家数 + 中位涨幅。"""
    r = conn.execute("SELECT trade_date FROM daily_bars WHERE trade_date<=? ORDER BY trade_date DESC LIMIT 1",
                     (date,)).fetchone()
    if not r:
        return None
    d = r[0]
    pcts = [x[0] for x in conn.execute("SELECT pct_chg FROM daily_bars WHERE trade_date=?", (d,)) if x[0] is not None]
    if not pcts:
        return None
    up = sum(1 for p in pcts if p > 0)
    dn = sum(1 for p in pcts if p < 0)
    med = sorted(pcts)[len(pcts) // 2]
    return {'date': d, 'n': len(pcts), 'up': up, 'dn': dn, 'up_ratio': up / len(pcts), 'median': med}


def _cycle_call(cyc, breadth):
    """综合判 上行/下行/震荡 + 评分 + 理由(白盒)。"""
    stage = cyc['stage'] if cyc else '未知'
    me = (cyc['money_effect'] or 0) if cyc else 0
    pr = (cyc['promotion_rate'] or 0) if cyc else 0
    score = 0
    reasons = []
    sm = _STAGE_SCORE.get(stage, 0)
    score += sm
    reasons.append(f"情绪={stage}({sm:+d})")
    if me > 0.01:
        score += 1; reasons.append(f"赚钱效应{me:+.3f}(+1)")
    elif me < 0:
        score -= 1; reasons.append(f"赚钱效应{me:+.3f}(-1)")
    if breadth:
        if breadth['up_ratio'] > 0.6:
            score += 1; reasons.append(f"上涨占比{breadth['up_ratio']:.0%}(+1)")
        elif breadth['up_ratio'] < 0.4:
            score -= 1; reasons.append(f"上涨占比{breadth['up_ratio']:.0%}(-1)")
    if pr > 0.4:
        score += 1; reasons.append(f"晋级率{pr:.0%}(+1)")
    elif 0 < pr < 0.25:
        score -= 1; reasons.append(f"晋级率{pr:.0%}(-1)")
    if score >= 2:
        name = '🔼 上行周期'
    elif score <= -2:
        name = '🔽 下行周期'
    else:
        name = '↔️ 震荡/中性'
    return name, score, reasons, stage


def _index_trend():
    """大盘指数趋势(上证+创业板, tushare index_daily): 返回 (score{-1,0,1}, 展示行, 截至日)。
    口径: 收盘>MA20 且 MA20>=MA60(多头排列)→+1; 收盘<MA20 且 MA20<MA60(空头)→-1。两指数合计压到±1。"""
    try:
        from datetime import timedelta
        from core.tushare_proxy import get_proxy
        p = get_proxy()
        end = datetime.now().strftime('%Y%m%d')
        start = (datetime.now() - timedelta(days=130)).strftime('%Y%m%d')
        score = 0
        disp = []
        asof = None
        for code, nm in [('000001.SH', '上证'), ('399006.SZ', '创业板指')]:
            try:
                df = p.index_daily(ts_code=code, start_date=start, end_date=end)
                if df is None or len(df) < 25:
                    continue
                df = df.sort_values('trade_date')
                closes = [float(x) for x in df['close'].tolist()]
                s = str(df['trade_date'].iloc[-1])
                asof = s[:10] if '-' in s else (f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) >= 8 else s)
                c = closes[-1]
                ma20 = sum(closes[-20:]) / 20
                ma60 = sum(closes[-60:]) / 60 if len(closes) >= 60 else ma20
                chg5 = (c - closes[-6]) / closes[-6] * 100 if len(closes) >= 6 else 0
                if c > ma20 and ma20 >= ma60:
                    st = '多头'; score += 1
                elif c < ma20 and ma20 < ma60:
                    st = '空头'; score -= 1
                else:
                    st = '纠缠'
                disp.append(f"{nm}{c:.0f}({st}/5日{chg5:+.1f}%)")
            except Exception:
                continue
        idx = 1 if score >= 1 else (-1 if score <= -1 else 0)
        return idx, ('大盘指数: ' + ' '.join(disp) if disp else None), asof
    except Exception:
        return 0, None, None


def _stale_warning(asof):
    """数据 asof 落后于最近应有交易日(按工作日推算) → 返回警告行, 否则 ''。兜底: 刷新任务没跑时早间播报会喊。"""
    from datetime import timedelta
    d = datetime.now() - timedelta(days=1)
    while d.weekday() >= 5:   # 跳过周六日
        d -= timedelta(days=1)
    exp = d.strftime('%Y-%m-%d')
    if asof and str(asof) < exp:
        return f"⚠️ 数据停在{asof}、未更新到最近交易日({exp})! 数据刷新可能没跑 → 下面是旧数据, 慎用"
    return ''


def brief(date=None, push=True):
    date = date or datetime.now().strftime('%Y-%m-%d')
    conn = get_conn()
    cyc = _latest_cycle(conn, date)
    breadth = _breadth(conn, date)
    recent = _recent_stages(conn, date)
    asof = cyc['trade_date'] if cyc else date
    try:
        from youzi.rules.three_rules import theme_resonance
        reso, rpct, _ = theme_resonance(asof)
    except Exception:
        reso, rpct = '未知', 0.0
    name, score, reasons, stage = _cycle_call(cyc, breadth)
    idx_score, idx_disp, idx_asof = _index_trend()
    if idx_score:
        score += idx_score
        reasons.append(f"大盘指数{'多头' if idx_score > 0 else '空头'}({idx_score:+d})")
        name = '🔼 上行周期' if score >= 2 else ('🔽 下行周期' if score <= -2 else '↔️ 震荡/中性')

    # v6.2 含义(把周期翻译成"今天能不能做、做哪档")
    if stage in ('退潮', '冰点') or score <= -2:
        v62 = "v6.2 → 规则静默期, 空仓为主, 别逆势抄底"
    elif reso == '脱节':
        v62 = "v6.2 → 主题脱节=历史失效区(R3曾崩48%), 暂停只观望"
    elif score >= 2 and reso == '强共振':
        v62 = "v6.2 → 可做, 优先🔥持续/🌟精英档, 单笔≤1%、同时≤2只"
    elif score >= 2:
        v62 = f"v6.2 → 可做但主题{reso}, 降仓谨慎"
    else:
        v62 = "v6.2 → 震荡期, 只接最强档或观望"

    lines = [f"【早间市场周期 {date} 盘前】(基于{asof}收盘)",
             f"{name}  (综合分{score:+d})",
             f"  判据: {', '.join(reasons)}",
             f"  近5日情绪: {'→'.join(recent)}"]
    stale = _stale_warning(asof)
    if stale:
        lines.insert(1, stale)
    if idx_disp:
        lines.append(f"  {idx_disp}" + (f" (截至{idx_asof})" if idx_asof else ""))
    if breadth:
        lines.append(f"  全市场广度: 涨{breadth['up']}/跌{breadth['dn']} 上涨占比{breadth['up_ratio']:.0%} 中位{breadth['median']:+.1f}%")
    if cyc:
        lines.append(f"  情绪面: 涨停{cyc['limit_up_count']}家 最高{cyc['max_height']}板 晋级率{(cyc['promotion_rate'] or 0):.0%} "
                     f"炸板率{(cyc['break_rate'] or 0):.0%} 赚钱效应{cyc['money_effect']}")
    lines.append(f"  主题共振: {reso}({rpct:.0%})")
    lines.append(f"→ {v62}")
    conn.close()

    out = '\n'.join(lines)
    print(out)
    if push:
        try:
            from youzi.shadow.daily_report import _push
            ok = _push(out)
            print(f"(早间播报已推飞书: {ok})")
        except Exception as e:
            print(f"(早间播报推送失败: {str(e)[:60]})")
    return out


def main():
    args = sys.argv[1:]
    push = '--no-push' not in args
    args = [a for a in args if a != '--no-push']
    date = args[0] if args else None
    brief(date=date, push=push)


if __name__ == '__main__':
    main()
