# -*- coding: utf-8 -*-
"""v6.2 哨兵 (supervisor) —— 独立监督三规则的实盘准确率 + 失效前兆领先预警 + 破阈值主动推飞书。

定位: 只读 youzi.db 统一影子表 shadow(strategy='v6.2' 已结算信号) + 情绪 + 主题共振;
      绝不碰 three_rules 核心逻辑、绝不碰 core、绝不实盘。
盘后接在 backfill/scan 之后跑(report() 末尾自动调用, push=False 随日报一起推),
也可单独运行:
  python -m youzi.rules.supervisor [日期]            # 跑一次(默认推飞书)
  python -m youzi.rules.supervisor [日期] --no-push  # 只打印不推
  python -m youzi.rules.supervisor health [日期]     # 强制输出周健康报告

阈值(用户 2026-06-14 定: 严格档): 连亏>=2 或 近10笔胜率<55% → 🔴 暂停告警。
"""
import sys
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')   # 计划任务重定向时防 gbk 崩(emoji/中文)
except Exception:
    pass
from datetime import datetime

from youzi.db import get_conn

# ---- 阈值(严格档, 用户 2026-06-14 拍板) ----
ROLL_N = 10                   # 滚动胜率窗口(笔)
WINRATE_FLOOR = 0.55          # 近 ROLL_N 笔胜率 < 55% → 🔴 暂停
MAX_CONSEC_LOSS = 2           # 连亏 >= 2 → 🔴 暂停
CALIB_MIN_N = 8               # 校准告警最小样本
CALIB_GAP_RED = 0.25          # 实测胜率比预期低 >25pp → 🔴 校准告警(该规则疑似失效)
DD_RED = -8.0                 # 影子累计回撤 <= -8% → 🔴 (回撤目标<10%, 提前一档刹车)
WEEKLY_DAY = 4                # 周五(Mon=0) 推绿色健康报告

# 各规则/档位 回测预期胜率(校准基准, 与 three_rules 台账口径一致)
EXPECT = {'R1': 0.79, 'R2': 0.59, 'R3': 0.72}
TIER_EXPECT = {'持续': 0.81, '精英': 0.73, '高信': 0.70, '基础': 0.60}


def _outcomes(conn):
    """已结算 v6.2 信号(统一影子表 shadow), 按信号日升序, 统一为 (win, ret)。
    shadow.ret/hit 已按 exit_rule 算好(R1/R3=D2O, R2=D3C), 直接用即可。"""
    out = []
    for r in conn.execute(
            "SELECT rule, code, name, trade_date, tier, ret, hit, backfilled_at "
            "FROM shadow WHERE strategy='v6.2' AND status='filled' ORDER BY trade_date, rule"):
        if r['ret'] is None:
            continue
        out.append({'rule': r['rule'], 'code': r['code'], 'name': r['name'], 'date': r['trade_date'],
                    'tier': r['tier'] or '基础', 'ret': r['ret'], 'win': int(r['hit'] or 0),
                    'settled': (r['backfilled_at'] or '')[:10]})
    return out


def _consec_losses(outs):
    n = 0
    for o in reversed(outs):
        if o['win'] == 0:
            n += 1
        else:
            break
    return n


def _wr(rows):
    if not rows:
        return (0, None, None)
    w = sum(o['win'] for o in rows)
    return (len(rows), w / len(rows), sum(o['ret'] for o in rows) / len(rows))


def _max_drawdown(outs):
    """等权微仓近似: 各笔 % 简单累加的回撤(够用作告警, 非精确净值)。"""
    run = peak = dd = 0.0
    for o in outs:
        run += o['ret']
        peak = max(peak, run)
        dd = min(dd, run - peak)
    return run, dd


def _regime(date):
    """领先指标: 主题共振 + 情绪阶段(失效前兆, 亏之前预警)。返回 (alerts, reso, stage)。"""
    from youzi.rules.three_rules import theme_resonance, _stage
    alerts = []
    try:
        reso, pct, _ = theme_resonance(date)
    except Exception:
        reso, pct = '未知', 0.0
    try:
        stage = _stage(date)
    except Exception:
        stage = '未知'
    if reso == '脱节':
        alerts.append(('🔴', f"主题共振=脱节({pct:.0%}) → 历史失效区(2025H2 R3 曾崩到48%)! 建议暂停实盘、只观望"))
    elif reso == '弱共振':
        alerts.append(('🟡', f"主题共振=弱共振({pct:.0%}) → 主线松动, 降仓谨慎"))
    if stage in ('退潮', '冰点'):
        alerts.append(('🟡', f"情绪={stage} → 规则静默期, 空仓为主(空仓也是纪律)"))
    elif stage == '高潮':
        alerts.append(('🟡', "情绪=高潮 → 过热, 大单易反转, 别接最后一棒"))
    return alerts, reso, stage


def supervise(date=None, push=True, force_health=False):
    """跑一次哨兵检查。返回消息文本(无异动且非周报日返回'')。"""
    date = date or datetime.now().strftime('%Y-%m-%d')
    conn = get_conn()
    outs = _outcomes(conn)
    content = []          # 除标题外的所有行
    critical = False

    # 🔵 今日结算播报(backfilled_at = 今天)
    today_settled = [o for o in outs if o['settled'] == date]
    if today_settled:
        seg = ' | '.join(f"{o['rule']} {o['name'] or o['code']}({o['code']}) {o['ret']:+.1f}%{'✓' if o['win'] else '✗'}"
                         for o in today_settled[:8])
        content.append(f"🔵 今日结算{len(today_settled)}笔: {seg}")

    # 🔴 暂停级: 连亏 / 滚动胜率 / 回撤 / 校准
    if outs:
        cl = _consec_losses(outs)
        if cl >= MAX_CONSEC_LOSS:
            critical = True
            content.append(f"🔴 暂停告警: 连亏{cl}笔(≥{MAX_CONSEC_LOSS}) → 建议暂停实盘、只留影子复盘")
        rn, rwr, rret = _wr(outs[-ROLL_N:])
        if rn >= ROLL_N and rwr is not None and rwr < WINRATE_FLOOR:
            critical = True
            content.append(f"🔴 暂停告警: 近{rn}笔胜率{rwr:.0%}(<{WINRATE_FLOOR:.0%}) 均{rret:+.1f}% → 建议暂停实盘")
        _, dd = _max_drawdown(outs)
        if dd <= DD_RED:
            critical = True
            content.append(f"🔴 回撤告警: 影子累计回撤{dd:.1f}%(≤{DD_RED}%) → 检查策略/暂停")
        for rule, exp in EXPECT.items():
            rr = [o for o in outs if o['rule'] == rule]
            if len(rr) >= CALIB_MIN_N:
                _, wr, _ = _wr(rr)
                if wr < exp - CALIB_GAP_RED:
                    critical = True
                    content.append(f"🔴 校准告警: {rule}实测{wr:.0%}(n={len(rr)}) 远低于预期{exp:.0%} → 该规则疑似失效")

    # 🟡 领先预警: 共振 / 情绪
    reg_alerts, reso, stage = _regime(date)
    for lvl, txt in reg_alerts:
        if lvl == '🔴':
            critical = True
        content.append(f"{lvl} 领先预警: {txt}")

    # 🟡 liveness: 启动期且共振却今日0信号 → 疑似数据未就绪/管线没跑(直击"静默空转")
    todays = conn.execute("SELECT COUNT(*) FROM shadow WHERE trade_date=? AND strategy='v6.2'",
                          (date,)).fetchone()[0]
    if stage == '启动' and reso not in ('脱节', '未知') and todays == 0:
        content.append("🟡 liveness: 今日=启动期且共振、却0条信号 → 疑似日线/逐笔未就绪或扫描没跑, 请查管线!")

    # 🟢 周健康报告(周五 或 强制)
    try:
        is_weekly = force_health or (datetime.strptime(date, '%Y-%m-%d').weekday() == WEEKLY_DAY)
    except Exception:
        is_weekly = force_health
    if is_weekly:
        if outs:
            tn, twr, tret = _wr(outs)
            _, rwr, _ = _wr(outs[-20:])
            run, dd = _max_drawdown(outs)
            content.append(f"🟢 周健康: 累计{tn}笔 总胜率{twr:.0%}/均{tret:+.1f}% | 近20笔胜率{(rwr or 0):.0%} | "
                           f"影子累计{run:+.1f}%/最大回撤{dd:.1f}%")
            cal = []
            for rule, exp in EXPECT.items():
                rr = [o for o in outs if o['rule'] == rule]
                if rr:
                    _, wr, _ = _wr(rr)
                    cal.append(f"{rule} {wr:.0%}/预期{exp:.0%}(n{len(rr)})")
            if cal:
                content.append("   规则校准: " + ' '.join(cal))
            tiers = []
            for t in ['持续', '精英', '高信', '基础']:
                rr = [o for o in outs if o['tier'] == t]
                if rr:
                    _, wr, _ = _wr(rr)
                    tiers.append(f"{t} {wr:.0%}(n{len(rr)})")
            if tiers:
                content.append("   档位: " + ' '.join(tiers))
        else:
            content.append("🟢 周健康: 实盘样本积累中(暂无已结算 live 信号)")

    conn.close()

    if not content:
        if push:
            print(f"(v6.2哨兵 {date}: 今日无异动、未到周报日, 不推送)")
        return ''

    head = f"【v6.2 哨兵 {date}】" + ("  ⚠️有暂停级告警" if critical else "")
    out = '\n'.join([head] + content)
    print(out)
    if push:
        try:
            from youzi.shadow.daily_report import _push
            ok = _push(out)
            print(f"(哨兵已推飞书: {ok})")
        except Exception as e:
            print(f"(哨兵推送失败: {str(e)[:60]})")
    return out


def main():
    args = sys.argv[1:]
    push = '--no-push' not in args
    args = [a for a in args if a != '--no-push']
    force_health = False
    if args and args[0] == 'health':
        force_health = True
        args = args[1:]
    date = args[0] if args else None
    supervise(date=date, push=push, force_health=force_health)


if __name__ == '__main__':
    main()
