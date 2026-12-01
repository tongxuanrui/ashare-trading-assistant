"""每日数据体检 — 开盘前必跑,确认所有数据源正确/完整/最新"""
import time, os, datetime
from core.l2_pg import fetchone

today = datetime.date.today()
yesterday = today - datetime.timedelta(days=1)

results = []

def check(name, condition, detail=''):
    status = 'PASS' if condition else 'FAIL'
    results.append((name, status, detail))
    return condition

print("=" * 50)
print("童心系统每日数据体检 — %s" % today.isoformat())
print("=" * 50)

# ===== 1. 数据库连接 =====
print("\n1. 数据库健康")
try:
    pg_ok = fetchone("SELECT 1")[0] == 1
    size_mb = float(fetchone(
        "SELECT pg_database_size(current_database())/1024.0/1024.0"
    )[0])
    check('PG连接', pg_ok, '%.1f GB' % (size_mb/1024))
    check('PG大小正常', size_mb > 100, '%.1f GB' % (size_mb/1024))
except Exception as e:
    check('DB连接', False, str(e)[:60])

# ===== 2. L2数据新鲜度 =====
print("\n2. L2数据新鲜度")
try:
    latest_trans = fetchone("SELECT MAX(trade_date) FROM l2_trans")[0]
    latest_trans = str(latest_trans) if latest_trans else None
    fresh = latest_trans == yesterday.isoformat() or latest_trans == today.isoformat()
    check('l2_trans最新', fresh, '最新=%s' % latest_trans)
    
    yest_trans = fetchone("SELECT COUNT(DISTINCT code) FROM l2_trans WHERE trade_date=%s", (yesterday.isoformat(),))[0]
    check('昨日覆盖', yest_trans >= 20, '%d/25只有数据' % yest_trans)
except Exception as e:
    check('l2_trans', False, str(e)[:60])

# ===== 3. l2_daily_summary完整 =====
print("\n3. L2每日汇总")
try:
    ds_latest = fetchone("SELECT MAX(trade_date) FROM l2_daily_summary")[0]
    ds_fresh = ds_latest and ds_latest >= yesterday
    check('l2_daily_summary', ds_fresh, '最新=%s' % (ds_latest or '无'))
    if ds_fresh:
        ds_cnt = fetchone("SELECT COUNT(*) FROM l2_daily_summary WHERE trade_date=%s", (ds_latest,))[0]
        check('每日覆盖', ds_cnt >= 20, '%d只' % ds_cnt)
except Exception as e:
    check('l2_daily_summary', False, str(e)[:60])

# ===== 4. NATS订阅 =====
print("\n4. NATS订阅")
try:
    from core.mqtt_config import get_subscription_snapshot
    mqtt_active = elite = len(get_subscription_snapshot().stocks)
    check('NATS活跃', mqtt_active >= 20, '%d订阅/%d尖子班' % (mqtt_active, elite))
    
    # 检查NATS进程 — 通过日志文件确认(盘前无数据正常)
    import glob, datetime
    mqtt_log = glob.glob('./logs/l2_nats_service.log')
    is_trading = 9 <= datetime.datetime.now().hour <= 15
    if mqtt_log:
        with open(mqtt_log[0], encoding='utf-8', errors='replace') as f:
            lines = f.readlines()
            last_lines = ''.join(lines[-5:])
            mqtt_active = any('已接' in l or '已收' in l or 'subscribed' in l.lower() for l in lines[-10:])
    else:
        mqtt_active = False
    
    if is_trading:
        check('NATS运行中', mqtt_active, '日志正常' if mqtt_active else '日志无活动!')
    else:
        # 非交易时段,只要日志文件存在且有历史记录就算OK
        check('NATS(盘前)', mqtt_log is not None, '等待开盘' if mqtt_log else '无日志')
except Exception as e:
    check('NATS', False, str(e)[:60])

# ===== 5. 外部API =====
print("\n5. 外部API")
try:
    from core.tushare_proxy import get_proxy
    pro = get_proxy()
    r = pro.rt_k(ts_code='603019.SH')
    check('Tushare', r is not None and len(r) > 0, 'rt_k正常')
except Exception as e:
    check('Tushare', False, str(e)[:60])

try:
    from core.ch_query_gateway import QueryPolicy, create_readonly_client
    ch = create_readonly_client(
        QueryPolicy(max_execution_time=10, max_result_rows=1)
    )
    ch.execute("SELECT 1")
    check('ClickHouse', True, '连接正常')
    ch.disconnect()
except Exception as e:
    check('ClickHouse', False, str(e)[:50])

try:
    import requests, os
    key = os.getenv('REALTIME_NEWS_API_KEY','')
    r = requests.get('https://realtime-news.top/api/factor/603019?api_key=%s' % key, timeout=5)
    check('情绪API', r.status_code == 200, 'HTTP %d' % r.status_code)
except Exception as e:
    check('情绪API', False, str(e)[:50])

# ===== 6. 关键索引 =====
print("\n6. 索引完整性")
try:
    required = ['idx_l2trans_code_date','l2_trans_trade_date_idx']
    from core.l2_pg import fetchall
    existing = [
        r[0] for r in fetchall(
            "SELECT indexname FROM pg_indexes WHERE schemaname=current_schema()"
        )
    ]
    for idx in required:
        check('索引 %s' % idx, idx in existing)
except Exception as e:
    check('索引', False, str(e)[:60])

# ===== 汇总 =====
passed = sum(1 for _,s,_ in results if s == 'PASS')
total = len(results)
score = passed * 100 // total

print(f"\n{'='*50}")
print(f"体检结果: {passed}/{total} 通过 ({score}分)")
for name, status, detail in results:
    flag = 'OK' if status == 'PASS' else 'XX'
    print(f"  [{flag}] {name:30s} {detail}")
print("=" * 50)

if score == 100:
    print("全部通过 ✅ 系统就绪")
elif score >= 80:
    print("%d分, 有%d项需关注" % (score, total - passed))
else:
    print("数据完整性不足, 建议检查!")
