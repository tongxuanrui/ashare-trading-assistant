import os
import sys
import tushare as ts
import pandas as pd
from datetime import datetime, timedelta

# 设置UTF-8编码
sys.stdout.reconfigure(encoding='utf-8')

# 初始化tushare
token = os.getenv('TUSHARE_TOKEN') or 'your_token_here'
pro = ts.pro_api(token)

# 监控股票池
watch_list = [
    {'code': '600010', 'name': '包钢股份', 'market': 'sh'},
    {'code': '002261', 'name': '拓维信息', 'market': 'sz'},
    {'code': '600206', 'name': '有研新材', 'market': 'sh'},
    {'code': '000762', 'name': '西藏矿业', 'market': 'sz'}
]

# 获取今日日期
today = datetime.now().strftime('%Y%m%d')

# 转换股票代码格式
def get_ts_code(code, market):
    suffix = '.SH' if market == 'sh' else '.SZ'
    return code + suffix

print(f"=== A股收盘复盘报告 ({datetime.now().strftime('%Y-%m-%d')}) ===\n")

# 1. 获取监控股票今日数据
print("【监控股票今日表现】")
for stock in watch_list:
    ts_code = get_ts_code(stock['code'], stock['market'])
    try:
        df = pro.daily(ts_code=ts_code, start_date=today, end_date=today)
        if not df.empty:
            row = df.iloc[0]
            change_pct = row['pct_chg']
            change_symbol = "涨" if change_pct > 0 else "跌" if change_pct < 0 else "平"
            print(f"{stock['name']}({stock['code']}): 收{row['close']:.2f}元, {change_symbol}{abs(change_pct):.2f}%, 成交{row['vol']/10000:.0f}万手, 成交额{row['amount']/10000:.0f}万")
    except Exception as e:
        print(f"获取 {stock['name']} 数据失败: {e}")

print("\n【大盘概况】")
try:
    # 上证指数
    sh_index = pro.index_daily(ts_code='000001.SH', start_date=today, end_date=today)
    if not sh_index.empty:
        row = sh_index.iloc[0]
        print(f"上证指数: {row['close']:.2f} ({row['pct_chg']:+.2f}%), 成交{row['amount']/100000000:.0f}亿")
    
    # 深证成指
    sz_index = pro.index_daily(ts_code='399001.SZ', start_date=today, end_date=today)
    if not sz_index.empty:
        row = sz_index.iloc[0]
        print(f"深证成指: {row['close']:.2f} ({row['pct_chg']:+.2f}%)")
    
    # 创业板指
    cy_index = pro.index_daily(ts_code='399006.SZ', start_date=today, end_date=today)
    if not cy_index.empty:
        row = cy_index.iloc[0]
        print(f"创业板指: {row['close']:.2f} ({row['pct_chg']:+.2f}%)")
except Exception as e:
    print(f"获取大盘数据失败: {e}")

print("\n【板块热点】")
try:
    # 获取行业板块涨幅排名
    industry = pro.ths_daily(start_date=today, end_date=today)
    if not industry.empty:
        industry = industry.sort_values('pct_change', ascending=False)
        print("行业板块涨幅前3:")
        for _, row in industry.head(3).iterrows():
            print(f"  {row['name']}: {row['pct_change']:+.2f}%")
        print("行业板块跌幅前3:")
        for _, row in industry.tail(3).iterrows():
            print(f"  {row['name']}: {row['pct_change']:+.2f}%")
except Exception as e:
    print(f"获取板块数据失败: {e}")

print("\n【资金流向】")
for stock in watch_list:
    try:
        # 获取个股资金流向
        ts_code = get_ts_code(stock['code'], stock['market'])
        df = pro.moneyflow(ts_code=ts_code, start_date=today, end_date=today)
        if not df.empty:
            row = df.iloc[0]
            net_mf = row['net_mf_amount'] / 10000  # 万元
            symbol = "流入" if net_mf > 0 else "流出"
            print(f"{stock['name']}: 主力{symbol} {abs(net_mf):.0f}万元")
    except Exception as e:
        pass

print("\n【龙虎榜检查】")
for stock in watch_list:
    try:
        ts_code = get_ts_code(stock['code'], stock['market'])
        lhb = pro.top_list(ts_code=ts_code, start_date=today, end_date=today)
        if not lhb.empty:
            print(f"{stock['name']} 今日上榜龙虎榜！")
    except Exception as e:
        pass

print("\n=== 复盘完成 ===")
