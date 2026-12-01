import os
import sys
sys.stdout.reconfigure(encoding='utf-8')
os.chdir('.')

import tushare as ts
from datetime import datetime, timedelta

# 初始化
token = os.getenv('TUSHARE_TOKEN')
pro = ts.pro_api(token)

# 获取昨日日期
today = datetime.now()
yesterday = today - timedelta(days=1)
if yesterday.weekday() == 6:  # 周日
    yesterday = yesterday - timedelta(days=2)
elif yesterday.weekday() == 5:  # 周六
    yesterday = yesterday - timedelta(days=1)

yesterday_str = yesterday.strftime('%Y%m%d')
print(f'昨日日期: {yesterday_str}')

# 监控股票池
stocks = [
    ('600010.SH', '包钢股份'),
    ('002261.SZ', '拓维信息'),
    ('600206.SH', '有研新材'),
    ('000762.SZ', '西藏矿业')
]

print('\n=== 监控股票昨日表现 ===')
for code, name in stocks:
    try:
        df = pro.daily(ts_code=code, trade_date=yesterday_str)
        if not df.empty:
            row = df.iloc[0]
            close = row['close']
            pct_chg = row['pct_chg']
            vol = row['vol'] / 10000
            print(f'{name}({code}): 收盘{close:.2f}, 涨跌{pct_chg:.2f}%, 成交量{vol:.2f}万手')
    except Exception as e:
        print(f'{name}({code}): 获取失败 - {e}')

# 获取大盘指数昨日数据
print('\n=== 大盘昨日表现 ===')
indices = [
    ('000001.SH', '上证指数'),
    ('399001.SZ', '深证成指'),
    ('399006.SZ', '创业板指')
]
for code, name in indices:
    try:
        df = pro.index_daily(ts_code=code, trade_date=yesterday_str)
        if not df.empty:
            row = df.iloc[0]
            close = row['close']
            pct_chg = row['pct_chg']
            print(f'{name}: {close:.2f} ({pct_chg:+.2f}%)')
    except Exception as e:
        print(f'{name}: 获取失败 - {e}')

# 获取行业板块行情
print('\n=== 行业板块涨跌前5 ===')
try:
    df = pro.ths_daily(trade_date=yesterday_str)
    if not df.empty:
        df_sorted = df.sort_values('pct_change', ascending=False)
        print('涨幅前5:')
        for _, row in df_sorted.head(5).iterrows():
            print(f'  {row["name"]}: +{row["pct_change"]:.2f}%')
        print('跌幅前5:')
        for _, row in df_sorted.tail(5).iterrows():
            print(f'  {row["name"]}: {row["pct_change"]:.2f}%')
except Exception as e:
    print(f'行业板块获取失败: {e}')

print('\n完成!')
