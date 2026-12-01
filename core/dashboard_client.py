"""
Dashboard API 客户端 — 童心自查入口
调用 localhost:18080 的 Dashboard API 获取系统状态
"""

import requests
from typing import Dict, Optional

BASE = "http://localhost:18080/api"

def _get(endpoint: str, timeout: int = 5) -> Optional[Dict]:
    try:
        r = requests.get(f"{BASE}/{endpoint}", timeout=timeout)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None

def health() -> str:
    """我还活着吗"""
    d = _get("health")
    if not d: return "Dashboard 不可达"
    u = d.get('uptime_seconds', 0)
    c = d.get('checks', {})
    return f"运行 {u/3600:.0f}h | DB:{c.get('database','?')} 内存:{c.get('memory','?')} 磁盘:{c.get('disk_d','?')}"

def system() -> str:
    """系统资源: CPU/内存/磁盘"""
    d = _get("system/info")
    if not d: return "无数据"
    cpu = d.get('cpu',{}).get('percent', '?')
    mem = d.get('memory',{}).get('percent', '?')
    disk = d.get('disk',{}).get('c',{}).get('percent', '?')
    db_size = d.get('db_size_mb', 0)
    return f"CPU:{cpu}% 内存:{mem}% C盘:{disk}% DB:{db_size/1024:.1f}GB"

def heartbeat_tasks() -> str:
    """心跳任务状态"""
    d = _get("heartbeat/tasks")
    if not d: return "无数据"
    tasks = d.get('tasks', [])
    active = [t for t in tasks if t.get('enabled')]
    return f"心跳任务: {len(active)}个活跃"

def l2_status() -> str:
    """MQTT L2数据状态(仅盘中9:00-15:00有效)"""
    import datetime
    h = datetime.datetime.now().hour
    if h < 9 or h > 15:
        return "L2: 非交易时段(盘后正常中断)"
    d = _get("level2/status")
    if not d: return "L2状态: 不可达"
    return f"L2: {d.get('status','?')} | {d.get('message','')[:60]}"

def tushare_ok() -> str:
    """Tushare连通性"""
    d = _get("external/tushare")
    if not d: return "Tushare: 不可达"
    return f"Tushare: {d.get('status')} - {d.get('message','')[:60]}"

def clickhouse_ok() -> str:
    """ClickHouse连通性"""
    d = _get("external/clickhouse")
    if not d: return "ClickHouse: 不可达"
    return f"ClickHouse: {d.get('status')} - {d.get('message','')[:60]}"

def cost() -> str:
    """API费用"""
    d = _get("cost/summary")
    if not d: return "费用: 无数据"
    return f"今日API: {d.get('today_cost_usd', '?')}$ | K2.6消耗..."

def data_health() -> str:
    """每日数据体检(开盘前跑)"""
    from core.daily_data_healthcheck import run_healthcheck
    return run_healthcheck()


def quick_check() -> str:
    """一键快速体检(开盘前用)"""
    lines = [
        "=== 童心系统体检 ===",
        health(),
        l2_status(),
        tushare_ok(),
        clickhouse_ok(),
        heartbeat_tasks(),
        system(),
    ]
    return "\n".join(lines)

if __name__ == "__main__":
    print(quick_check())
