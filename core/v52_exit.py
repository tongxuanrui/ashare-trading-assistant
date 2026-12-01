# -*- coding: utf-8 -*-
"""AB 持仓自适应出场引擎。

入场信号由外围珍宝岛 AB 模式确认；本模块不读取或修改 v5.2/v6.2
核心评分逻辑。止损、移动止盈启动点和回撤空间按入场前波动率分档，
最长持有期统一为 10 个交易日。
"""
import sys,io,os
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import date,timedelta
from functools import lru_cache
import statistics


@lru_cache(maxsize=512)
def get_volatility_exit_profile(code: str, entry_date: str | None = None) -> dict:
    """Build a no-lookahead trailing profile from pre-entry volatility."""
    pure = str(code or "").replace(".SH", "").replace(".SZ", "")[:6]
    try:
        as_of = date.fromisoformat(str(entry_date or date.today().isoformat())[:10])
    except ValueError:
        as_of = date.today()
    try:
        from core.tushare_proxy import get_proxy
        ts_code = pure + (".SH" if pure.startswith("6") else ".SZ")
        frame = get_proxy().daily(
            ts_code=ts_code,
            start_date=(as_of - timedelta(days=90)).strftime("%Y%m%d"),
            end_date=as_of.strftime("%Y%m%d"),
            fields="ts_code,trade_date,high,low,close,pre_close",
            limit=60,
        )
        ranges = []
        if frame is not None and not frame.empty:
            for _, row in frame.sort_values("trade_date").tail(20).iterrows():
                high, low = float(row["high"]), float(row["low"])
                previous = float(row["pre_close"] or 0)
                if previous > 0:
                    true_range = max(
                        high - low, abs(high - previous), abs(low - previous)
                    )
                    ranges.append(true_range / previous * 100)
        atr_pct = statistics.median(ranges) if ranges else 4.0
    except Exception:
        atr_pct = 4.0
    if atr_pct <= 2.5:
        band, arm_pct, giveback_pct, hard_stop_pct = "low", 3.0, 2.0, 5.5
    elif atr_pct <= 4.5:
        band, arm_pct, giveback_pct, hard_stop_pct = "medium", 4.5, 3.0, 7.0
    elif atr_pct <= 7.0:
        band, arm_pct, giveback_pct, hard_stop_pct = "high", 6.0, 4.5, 9.0
    else:
        band, arm_pct, giveback_pct, hard_stop_pct = "extreme", 8.0, 6.0, 10.0
    return {
        "band": band,
        "atr_pct": round(atr_pct, 3),
        "trail_arm_pct": arm_pct,
        "trail_giveback_pct": giveback_pct,
        "hard_stop_pct": hard_stop_pct,
        "max_hold_days": 10,
    }


@lru_cache(maxsize=128)
def _open_dates(start_iso: str, end_iso: str) -> tuple[str, ...]:
    try:
        from core.tushare_proxy import get_proxy
        frame = get_proxy().trade_cal(
            exchange="SSE", start_date=start_iso.replace("-", ""),
            end_date=end_iso.replace("-", ""), is_open="1",
            fields="cal_date,is_open",
        )
        if frame is not None and not frame.empty:
            return tuple(sorted(str(value) for value in frame["cal_date"].tolist()))
    except Exception:
        pass
    return ()


def trading_sessions_held(entry_date: date, today: date) -> int:
    dates = _open_dates(entry_date.isoformat(), today.isoformat())
    if dates:
        entry_key = entry_date.strftime("%Y%m%d")
        return sum(value > entry_key for value in dates)
    return max(0, (today - entry_date).days)

# ═══════════ 妖股过滤器 ═══════════
def is_runner_stock(code: str) -> bool:
    """检查是否为妖股 (振幅>6% 或 大单净额>5000万) → 跳过"""
    try:
        from core.tushare_proxy import get_proxy
        from youzi.micro.ch import query as chq
        pro = get_proxy()
        
        # 近5日振幅
        ts = f'{code}.SH' if code.startswith('6') else f'{code}.SZ'
        df = pro.daily(ts_code=ts, limit=6)
        if df is not None and len(df) >= 5:
            amps = []
            for _,r in df.iterrows():
                h,l,c = float(r['high']),float(r['low']),float(r['close'])
                if c > 0:
                    amps.append((h-l)/c*100)
            avg_amp = sum(amps[-5:]) / len(amps[-5:])
            if avg_amp >= 6.0:
                return True
        
        # 当日大单净额 (深市=trans, 沪市=ngts_tick WHERE TickType='T')
        try:
            tbl = 'ngts_tick' if code.startswith('6') else 'trans'
            col = 'Price*Volume' if code.startswith('6') else 'TradePrice*TradeVolume'
            td = date.today().isoformat()
            if code.startswith('6'):
                rows = chq(f"SELECT sumIf({col},BuyNo>SellNo AND {col}>=1000000) - sumIf({col},BuyNo<SellNo AND {col}>=1000000) FROM {tbl} WHERE SecurityID='{code}' AND TradeDate='{td}' AND TickType='T'")
            else:
                rows = chq(f"SELECT sumIf({col},BuyNo>SellNo AND {col}>=1000000) - sumIf({col},BuyNo<SellNo AND {col}>=1000000) FROM {tbl} WHERE SecurityID='{code}' AND TradeDate='{td}'")
            if rows and rows[0] and rows[0][0]:
                big_net = float(rows[0][0])
                if big_net > 50000000:
                    return True
        except:
            pass
        
        return False
    except:
        return False


# ═══════════ v5.2出场计算 ═══════════
def compute_exit_lines(
    entry_price: float,
    current_high: float = None,
    profile: dict | None = None,
) -> dict:
    """
    返回:
    {
        'hard_stop': -7% 硬止损价,
        'trail_arm': 移动止盈启动价 (+3%),
        'trail_stop': 移动止盈触发价 (最高价*0.98),
        'armed': 是否已启动,
        'max_hold_days': 10,
    }
    """
    profile = profile or {
        "band": "baseline", "atr_pct": None, "trail_arm_pct": 3.0,
        "trail_giveback_pct": 2.0, "hard_stop_pct": 7.0,
        "max_hold_days": 10,
    }
    hard_stop_pct = float(profile.get("hard_stop_pct", 7.0))
    arm_pct = float(profile.get("trail_arm_pct", 3.0))
    giveback_pct = float(profile.get("trail_giveback_pct", 2.0))
    hard_stop = round(entry_price * (1 - hard_stop_pct / 100), 2)
    trail_arm = round(entry_price * (1 + arm_pct / 100), 2)
    
    armed = current_high and current_high >= trail_arm
    trail_stop = (
        round(current_high * (1 - giveback_pct / 100), 2)
        if armed else None
    )
    
    # 有效卖出线 = max(硬止损, 移动止盈)
    effective = max(hard_stop, trail_stop or 0)
    
    return {
        'hard_stop': hard_stop,
        'trail_arm': trail_arm,
        'trail_stop': trail_stop,
        'armed': armed,
        'effective_exit': effective,
        'max_hold_days': int(profile.get('max_hold_days', 10)),
        'trail_arm_pct': arm_pct,
        'trail_giveback_pct': giveback_pct,
        'hard_stop_pct': hard_stop_pct,
        'volatility_band': profile.get('band', 'baseline'),
        'atr_pct': profile.get('atr_pct'),
    }


# ═══════════ 心跳集成: 检查所有v5.2建仓的出场状态 ═══════════
def check_v52_exits(db_path: str = None) -> list:
    """
    检查所有活跃v5.2持仓 → 返回需卖出的列表
    每心跳周期调用, 同时更新最高价
    """
    from core.l2_pg import fetchall, connection
    holdings = fetchall("""
        SELECT h.code, h.name, h.total_after, h.cost_price, h.entry_date,
               h.stop_loss, h.highest_price
        FROM holdings h
        WHERE h.total_after>0
          AND h.stop_loss IS NOT NULL
          AND (h.exit_strategy='v52_core' OR h.exit_strategy IS NULL)
    """)
    if not holdings:
        return []
    
    from core.realtime_api import get_price_now
    
    alerts = []
    today = date.today()
    updates = []  # 需要更新highest_price的记录
    
    for code, name, shares, cost, entry_date_str, db_stop, highest_db in holdings:
        pure = code.replace('.SH','').replace('.SZ','')
        shares_int = int(shares) if shares else 0
        
        price_info = get_price_now(pure)
        if not price_info:
            continue
        current = float(price_info['price'])
        cost_f = float(cost) if cost else current
        
        # 更新最高价
        highest = current
        if highest_db:
            highest = max(highest, float(highest_db))
        if current > (highest_db or 0):
            updates.append((current, code))
        
        profile = get_volatility_exit_profile(pure, str(entry_date_str or "")[:10])
        exit_lines = compute_exit_lines(cost_f, highest, profile)
        
        if entry_date_str:
            try:
                entry_date_d = date.fromisoformat(str(entry_date_str)[:10])
                hold_days = trading_sessions_held(entry_date_d, today)
            except:
                hold_days = 0
        else:
            hold_days = 0
        
        alert = None
        
        # 触发判断 (优先级: 硬止损 > 移动止盈 > 到期)
        if current <= exit_lines['hard_stop']:
            alert = {
                'type': 'hard_stop',
                'code': code, 'name': name,
                'cost': float(cost), 'price': current,
                'exit': exit_lines['hard_stop'],
                'loss_pct': round((current - float(cost)) / float(cost) * 100, 1),
                'hard_stop_pct': exit_lines['hard_stop_pct'],
                'volatility_band': exit_lines['volatility_band'],
                'msg': (
                    f'🔴 硬止损 | {code} {name}: {current:.2f} 跌破'
                    f'{exit_lines["hard_stop"]:.2f} '
                    f'(-{exit_lines["hard_stop_pct"]:.1f}%，'
                    f'{exit_lines["volatility_band"]}波动档)，建议立即复核'
                )
            }
        elif exit_lines['armed'] and current <= exit_lines['trail_stop']:
            profit = (current - float(cost)) / float(cost) * 100
            alert = {
                'type': 'trail_stop',
                'code': code, 'name': name,
                'cost': float(cost), 'price': current,
                'exit': exit_lines['trail_stop'],
                'highest': highest,
                'profit_pct': round(profit, 1),
                'msg': f'🟠 移动止盈 | {code} {name}: {current:.2f} 回落触发 最高{highest:.2f}(+{round((highest-float(cost))/float(cost)*100,1)}%) 锁利{round(profit,1)}%'
            }
        elif hold_days >= exit_lines['max_hold_days']:
            profit = (current - float(cost)) / float(cost) * 100
            alert = {
                'type': 'max_hold',
                'code': code, 'name': name,
                'cost': float(cost), 'price': current,
                'hold_days': hold_days,
                'profit_pct': round(profit, 1),
                'msg': f'🟡 到期卖出 | {code} {name}: 持有{hold_days}日 现价{current:.2f} 收益{round(profit,1)}%'
            }
        elif exit_lines['armed'] and current > exit_lines['hard_stop'] * 1.05:
            # 接近硬止损但未触发 → 预警
            dist = (current - exit_lines['hard_stop']) / exit_lines['hard_stop'] * 100
            if dist < 3:
                alert = {
                    'type': 'near_stop',
                    'code': code, 'name': name,
                    'cost': float(cost), 'price': current,
                    'exit': exit_lines['hard_stop'],
                    'distance': round(dist, 1),
                    'msg': f'⚠️ 靠近止损 | {code} {name}: {current:.2f} 距{exit_lines["hard_stop"]:.2f}仅{dist:.1f}%'
                }
        
        if alert:
            alerts.append(alert)
    
    # 回写最高价到DB
    if updates:
        with connection() as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    "UPDATE holdings SET highest_price=%s WHERE code=%s",
                    updates,
                )
    return alerts


# ═══════════ 仓位控制 ═══════════
def check_position_limit(db_path: str = None) -> dict:
    """检查是否超仓位上限: 最多5只, 总仓位75%, 单只15%"""
    # 读实际总资金 (从system_config, 默认15万)
    from core.business_config import get_raw
    from core.l2_pg import fetchone
    total_equity = 150000
    try:
        total_equity = float(get_raw("total_equity", total_equity))
    except:
        pass
    row=fetchone("""
        SELECT count(*),COALESCE(sum(total_after*cost_price),0)
        FROM holdings WHERE total_after>0
    """)
    count=row[0] if row else 0
    total_val=row[1] if row and row[1] else 0
    return {
        'positions': int(count or 0),
        'max_positions': 5,
        'total_value': float(total_val or 0),
        'max_value': total_equity*0.75,
        'per_slot': total_equity*0.15,
        'can_open': int(count or 0)<5 and float(total_val or 0)<total_equity*0.75,
        'reason': 'OK' if (int(count or 0)<5 and float(total_val or 0)<total_equity*0.75) else 
                  '满仓' if int(count or 0)>=5 else '超过75%总仓'
    }


# ═══════════ 建仓前置检查 ═══════════
def pre_entry_check(code: str, entry_price: float, qty: int = 0) -> dict:
    """建仓前检查: 识别妖股但不拒绝 只标注提醒"""
    runner=is_runner_stock(code)
    profile=get_volatility_exit_profile(code, date.today().isoformat())
    lines=compute_exit_lines(entry_price, profile=profile)
    return {
        'ok': True,
        'warning': '⚠️波动大 机会大风险也大' if runner else None,
        'is_runner': runner,
        'exit_profile': profile,
        'exit_lines': lines
    }


# ═══════════ 建仓时自动设置 ═══════════
def setup_v52_exit(code: str, entry_price: float, qty: int = 0) -> dict:
    """建仓时调用 返回应写入holdings的字段 (自动跑前置检查)"""
    check=pre_entry_check(code, entry_price, qty)
    if not check['ok']:
        return {'error': check['reason']}
    lines=check['exit_lines']
    return {
        'stop_loss': lines['hard_stop'],
        'entry_date': date.today().isoformat(),
        'exit_strategy': 'v52_core',
        'trail_arm': lines['trail_arm'],
        'trail_giveback_pct': lines['trail_giveback_pct'],
        'max_hold_days': lines['max_hold_days'],
        'volatility_band': lines['volatility_band'],
        'entry_atr_pct': lines['atr_pct'],
        'pre_check': check.get('warning') or 'ok'
    }


if __name__ == '__main__':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    # 测试
    for entry in [66.0, 29.11]:
        lines = compute_exit_lines(entry)
        print(f'买入{entry}: 硬止{lines["hard_stop"]} 启动{lines["trail_arm"]} 移止{lines["trail_stop"] or "未启动"}')
    
    # 测试妖股过滤器
    for code in ['300476','603728']:
        print(f'{code} 妖股: {is_runner_stock(code)}')
