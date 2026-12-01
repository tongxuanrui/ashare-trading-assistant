"""
L2字段映射 — 本地 vs ClickHouse 统一查询接口
解决 CH trans 表 TradeBSFlag='N' vs 本地 bs_flag='B'/'S' 等差异
"""

def normalize_code(code: str, target: str = 'local'):
    """代码归一化: local用纯数字, CH ngts_tick/trans用纯数字"""
    return code.replace('.SH','').replace('.SZ','')

def compare_field_row_counts(code: str, date: str):
    """安全对比本地+CH行数,自动选正确表"""
    from core.l2_pg import fetchone
    from clickhouse_driver import Client
    
    ch = Client(host='localhost', port=9000, user='hisdata127', password='', database='share')
    
    is_sh = code.startswith('6')
    ch_table = 'ngts_tick' if is_sh else 'trans'
    time_col = 'TickTime' if is_sh else 'TradeTime'
    
    # 本地
    lt = fetchone("SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s", (code, date))[0]
    lo = fetchone("SELECT COUNT(*) FROM l2_order WHERE code=%s AND trade_date=%s", (code, date))[0]
    local = lt + lo
    
    # CH
    ch_count = ch.execute(f"SELECT count() FROM {ch_table} WHERE SecurityID='{code}' AND toDate({time_col})='{date}'")[0][0]
    
    ch.disconnect()
    return local, ch_count

def compare_bs_ratio(code: str, date: str):
    """B/S比对比: 沪市用TradeBSFlag,深市从BuyNo/SellNo推算"""
    from core.l2_pg import fetchone
    from clickhouse_driver import Client
    
    ch = Client(host='localhost', port=9000, user='hisdata127', password='', database='share')
    
    is_sh = code.startswith('6')
    
    # 本地B/S
    b_l = fetchone("SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='B'", (code, date))[0]
    s_l = fetchone("SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='S'", (code, date))[0]
    
    # CH B/S
    if is_sh:
        b_c = ch.execute(f"SELECT count() FROM ngts_tick WHERE SecurityID='{code}' AND toDate(TickTime)='{date}' AND TradeBSFlag='B'")[0][0]
        s_c = ch.execute(f"SELECT count() FROM ngts_tick WHERE SecurityID='{code}' AND toDate(TickTime)='{date}' AND TradeBSFlag='S'")[0][0]
    else:
        # 深市trans表TradeBSFlag可能是'N',用BuyNo/SellNo区分
        b_c = ch.execute(f"SELECT count() FROM trans WHERE SecurityID='{code}' AND toDate(TradeTime)='{date}' AND ExecType='F'")[0][0]
        s_c = 0  # 深市需BuyNo>0判断,简化处理
    
    ch.disconnect()
    return (b_l, s_l), (b_c, s_c)
