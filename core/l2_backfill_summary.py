"""L2每日汇总批量回填 — 补齐缺失日期的l2_daily_summary"""
import sys; sys.path.insert(0, '.')
from datetime import datetime, timedelta

from core.l2_summary import compute_and_store_l2_summary

def backfill_summary(days_back: int = 7):
    """回填最近N天的l2_daily_summary"""
    from core.mqtt_config import get_subscription_snapshot
    codes = list(get_subscription_snapshot().stocks)
    
    # 需要回填的日期
    today = datetime.now()
    dates = []
    for i in range(days_back):
        d = today - timedelta(days=i+1)
        if d.weekday() >= 5:  # 跳过周末
            continue
        dates.append(int(d.strftime('%Y%m%d')))
    
    results = {'total': 0, 'filled': 0, 'skipped': 0, 'errors': 0}
    
    for date in sorted(dates):
        for code in codes:
            results['total'] += 1
            try:
                r = compute_and_store_l2_summary(code, date)
                if r and r.get("trans", {}).get("total", 0) > 0:
                    results['filled'] += 1
                else:
                    results['skipped'] += 1
            except Exception as e:
                results['errors'] += 1
                if results['errors'] <= 3:
                    print(f"  {code} {date} error: {str(e)[:60]}")
    
    print(f"回填完成: {results['filled']}只补充/{results['skipped']}只跳过/{results['errors']}只异常")
    return results

if __name__ == '__main__':
    backfill_summary(days_back=7)
