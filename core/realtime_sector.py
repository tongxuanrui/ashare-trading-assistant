"""实时板块数据 — 从池内股票聚合计算,不依赖过期表"""
import sqlite3
from datetime import datetime, timedelta

def get_realtime_sector_heat(sector_name: str) -> dict:
    """基于池内同板块股票实时计算板块热度"""
    from core.business_store import sector_codes
    members = [
        code.replace('.SH','').replace('.SZ','')
        for code in sector_codes(sector_name)
    ]
    
    if not members:
        return {'phase': '未知', 'heat': 0, 'member_count': len(members), 'up': 0, 'down': 0, 'sampled': 0, 'source': 'no_members'}
    
    # 用rt_k批量获取实时价格
    prices = {}
    try:
        import tushare as ts, os
        pro = ts.pro_api(os.getenv('TUSHARE_TOKEN'))
        for code in members[:20]:  # 限制20只
            ts_code = code + ('.SZ' if code.startswith(('0','3')) else '.SH')
            df = pro.query('rt_k', ts_code=ts_code)
            if len(df) > 0:
                cp = float(df.iloc[0]['close'])
                pc = float(df.iloc[0]['pre_close'])
                chg = (cp / pc - 1) * 100 if pc else 0
                prices[code] = {'price': cp, 'chg_pct': chg}
    except:
        pass
    
    if not prices:
        return {'phase': '未知', 'heat': 0, 'member_count': len(members), 'up': 0, 'down': 0, 'sampled': 0, 'source': 'api_failed'}
    
    # 计算板块平均涨跌幅
    changes = [v['chg_pct'] for v in prices.values()]
    avg_chg = sum(changes) / len(changes)
    up_count = sum(1 for c in changes if c > 0)
    down_count = sum(1 for c in changes if c < 0)
    
    # 判断阶段
    if avg_chg > 3: phase = '主升期'
    elif avg_chg > 1: phase = '启动期'
    elif avg_chg > -1: phase = '震荡'
    elif avg_chg > -3: phase = '退潮初期'
    else: phase = '退潮期'
    
    return {
        'phase': phase,
        'heat': round(avg_chg, 1),
        'member_count': len(members),
        'sampled': len(prices),
        'up': up_count,
        'down': down_count,
        'source': 'rt_k实时',
        'checked_at': datetime.now().isoformat()
    }

if __name__ == '__main__':
    for s in ['算力','锂电池','有色金属']:
        h = get_realtime_sector_heat(s)
        print(f'{s}: {h["phase"]} 均涨{h["heat"]:+.1f}% ({h["up"]}涨{h["down"]}跌) sample={h["sampled"]}')
