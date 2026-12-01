"""
MA60突破监控 — SOUL#48 强制推送
接入心跳流程,每15分钟检查监控池所有股票的MA60状态
"""
import os, sys, sqlite3
sys.path.insert(0, '.')

def check_ma60_breakthrough() -> list:
    """
    检查监控池是否有股票突破/跌破MA60
    Returns: [(code, name, direction, price, ma60, pct)]
    """
    try:
        import tushare as ts
        pro = ts.pro_api(os.getenv('TUSHARE_TOKEN'))
        
        # 获取监控池
        db = sqlite3.connect('./data/openclaw.db')
        codes = [r[0].split('.')[0] for r in db.execute('select code from watchlist').fetchall()]
        db.close()
        
        alerts = []
        for code in codes[:25]:  # 限25只防API限流
            try:
                # 实时价
                rt = pro.rt_k(ts_code=f'{code}.SH' if code.startswith('6') else f'{code}.SZ')
                if rt.empty:
                    continue
                price = float(rt['close'].iloc[0])
                pre_close = float(rt['pre_close'].iloc[0])
                
                # 日K线取MA60
                k = pro.daily(ts_code=f'{code}.SH' if code.startswith('6') else f'{code}.SZ',
                             start_date='20260101', end_date='20260601',
                             fields='trade_date,close')
                if k.empty or len(k) < 60:
                    continue
                k = k.sort_values('trade_date', ascending=False)
                ma60 = float(k['close'].head(60).mean())
                
                # 判断突破/跌破
                pct = (price/ma60 - 1) * 100
                if abs(pct) < 2:  # 误差范围内不告警
                    # 检查前一天是否在MA60另一侧
                    yesterday_close = float(k['close'].iloc[1]) if len(k) > 1 else pre_close
                    was_below = yesterday_close < ma60
                    is_above = price > ma60
                    was_above = yesterday_close > ma60
                    is_below = price < ma60
                    
                    if was_below and is_above:
                        alerts.append((code, rt['name'].iloc[0], 'BREAK', price, ma60, pct))
                    elif was_above and is_below:
                        alerts.append((code, rt['name'].iloc[0], 'BREAKDOWN', price, ma60, pct))
            except:
                continue
        
        return sorted(alerts, key=lambda x: abs(x[5]), reverse=True)
    except Exception as e:
        print(f'MA60 check error: {e}')
        return []


if __name__ == '__main__':
    alerts = check_ma60_breakthrough()
    if alerts:
        print(f'MA60信号 {len(alerts)}个:')
        for c,n,d,p,m,pct in alerts:
            print(f'  {c} {n}: {d} 现{p} MA60={m:.2f} ({pct:+.1f}%)')
    else:
        print('无MA60突破/跌破信号')
