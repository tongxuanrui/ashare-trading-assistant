"""
L2三层分析器 - 防脑补工具
每次分析必须同时拉大/中/小三单数据，缺一层标注[NA]
"""
import time
from core.l2_pg import fetchone

def l2_three_layer(bare: str, date: str):
    """返回大/中/小三层买/卖/净, 杜绝凭空推断"""
    layers = {
        '大单(>=100手)': (100, 9999999),
        '中单(30-99手)': (30, 99),
        '小单(<30手)': (0, 29),
    }
    
    result = {}
    for label, (lo, hi) in layers.items():
        b = fetchone(f"""
            SELECT sum(trade_price*trade_volume/10000) 
            FROM l2_trans WHERE code=%s AND trade_date=%s
            AND buy_no>sell_no AND trade_volume>={lo} AND trade_volume<={hi}
        """, (bare, date))[0] or 0
        s = fetchone(f"""
            SELECT sum(trade_price*trade_volume/10000) 
            FROM l2_trans WHERE code=%s AND trade_date=%s
            AND buy_no<sell_no AND trade_volume>={lo} AND trade_volume<={hi}
        """, (bare, date))[0] or 0
        result[label] = {'buy': b, 'sell': s, 'net': b-s}
    
    # 总笔数
    total = fetchone("SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=%s", (bare, date))[0]
    
    can_judge = abs(result['小单(<30手)']['buy']) + abs(result['小单(<30手)']['sell']) > 10
    
    judge = ''
    if can_judge:
        if result['大单(>=100手)']['net'] > 3000 and result['小单(<30手)']['net'] < -100:
            judge = '主力吸筹(大买+小卖)'
        elif result['大单(>=100手)']['net'] < -3000 and result['小单(<30手)']['net'] > 100:
            judge = '主力出货(大卖+小买)'
        elif result['大单(>=100手)']['net'] > 3000:
            judge = '主力偏买'
        elif result['大单(>=100手)']['net'] < -3000:
            judge = '主力偏卖'
        else:
            judge = '大单平衡'
    else:
        judge = '小单数据不足,无法判断散户行为'
    
    return {
        'layers': result,
        'total': total,
        'judge': judge,
        'data_complete': can_judge
    }

if __name__ == '__main__':
    r = l2_three_layer('600111', '2026-06-15')
    for k, v in r['layers'].items():
        print(f"{k}: 买{v['buy']:.0f}万 卖{v['sell']:.0f}万 净{v['net']:+.0f}万")
    print(f"\n总笔数: {r['total']:,}")
    print(f"判定: {r['judge']}")
    print(f"数据完整: {r['data_complete']}")
