"""
OpenClaw 嵌入式企业级监控服务 v2.0
=====================================
位置: ./services/monitor/monitor_server.py
定位: OpenClaw 体系的原生监控模块，非外挂
特性:
  - 数据库连接池
  - 文件变化实时监控（memory/*.json, logs/*.log）
  - Agent 生命周期追踪
  - Windows 服务状态查询
  - WebSocket 实时推送
  - 全局异常处理 + 限流 + 缓存
"""
import asyncio
import json
import logging
import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from core.l2_pg import fetchall_dict as l2_fetchall, fetchone as l2_fetchone
from core.mqtt_config import get_subscription_snapshot

import psutil
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

# ============ 路径配置（基于 workspace 根目录） ============
WORKSPACE = Path(__file__).parent.parent.parent.resolve()
OPENCLAW_ROOT = WORKSPACE.parent
DB_PATH = Path("./data/openclaw.db")
FALLBACK_DB = WORKSPACE / "data" / "openclaw.db"
if not DB_PATH.exists() and FALLBACK_DB.exists():
    DB_PATH = FALLBACK_DB

# ============ 日志 ============
LOG_DIR = WORKSPACE / "logs"
MONITOR_LOG = LOG_DIR / "monitor_service.log"
LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(str(MONITOR_LOG), encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ]
)
logger = logging.getLogger("openclaw.monitor")

# ============ 数据库连接池 ============
class ConnectionPool:
    def __init__(self, db_path: Path, max_size: int = 5):
        self.db_path = db_path
        self.max_size = max_size
        self._pool: List[sqlite3.Connection] = []
        self._lock = threading.Lock()
        self._local = threading.local()
    
    def _create_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn
    
    def get(self) -> sqlite3.Connection:
        if hasattr(self._local, 'conn') and self._local.conn:
            return self._local.conn
        with self._lock:
            if self._pool:
                conn = self._pool.pop()
            else:
                conn = self._create_conn()
            self._local.conn = conn
            return conn
    
    def release(self):
        if hasattr(self._local, 'conn') and self._local.conn:
            with self._lock:
                if len(self._pool) < self.max_size:
                    self._pool.append(self._local.conn)
                else:
                    self._local.conn.close()
            self._local.conn = None
    
    def close_all(self):
        with self._lock:
            for conn in self._pool:
                conn.close()
            self._pool.clear()

pool = ConnectionPool(DB_PATH)

@contextmanager
def get_db():
    conn = pool.get()
    try:
        yield conn
    finally:
        pool.release()

def query_all(conn, sql: str, params=()) -> List[Dict]:
    cursor = conn.execute(sql, params)
    return [dict(row) for row in cursor.fetchall()]

def query_one(conn, sql: str, params=()) -> Optional[Dict]:
    cursor = conn.execute(sql, params)
    row = cursor.fetchone()
    return dict(row) if row else None

# ============ 内存缓存 ============
class MemoryCache:
    def __init__(self):
        self._cache: Dict[str, Tuple[Any, float]] = {}
        self._lock = threading.Lock()
    
    def get(self, key: str) -> Any:
        with self._lock:
            if key in self._cache:
                value, expire = self._cache[key]
                if time.time() < expire:
                    return value
                del self._cache[key]
            return None
    
    def set(self, key: str, value: Any, ttl: int = 10):
        with self._lock:
            self._cache[key] = (value, time.time() + ttl)
    
    def clear(self):
        with self._lock:
            self._cache.clear()

cache = MemoryCache()

import functools
import inspect

def cached(ttl: int = 10):
    def decorator(func: Callable):
        sig = inspect.signature(func)
        if asyncio.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                cache_key = f"{func.__name__}:{str(args)}:{str(kwargs)}"
                cached_value = cache.get(cache_key)
                if cached_value is not None:
                    return cached_value
                result = await func(*args, **kwargs)
                cache.set(cache_key, result, ttl)
                return result
            async_wrapper.__signature__ = sig
            return async_wrapper
        else:
            @functools.wraps(func)
            def sync_wrapper(*args, **kwargs):
                cache_key = f"{func.__name__}:{str(args)}:{str(kwargs)}"
                cached_value = cache.get(cache_key)
                if cached_value is not None:
                    return cached_value
                result = func(*args, **kwargs)
                cache.set(cache_key, result, ttl)
                return result
            sync_wrapper.__signature__ = sig
            return sync_wrapper
    return decorator

# ============ 限流器 ============
class RateLimiter:
    def __init__(self, max_requests: int = 120, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window = window_seconds
        self._requests: Dict[str, List[float]] = defaultdict(list)
        self._lock = threading.Lock()
    
    def is_allowed(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            reqs = self._requests[key]
            self._requests[key] = [r for r in reqs if now - r < self.window]
            if len(self._requests[key]) >= self.max_requests:
                return False
            self._requests[key].append(now)
            return True

rate_limiter = RateLimiter()

# ============ FastAPI 应用 ============
app = FastAPI(
    title="OpenClaw Embedded Monitor",
    description="OpenClaw 原生嵌入式监控服务",
    version="2.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def add_process_time_header(request: Request, call_next):
    start_time = time.time()
    response = await call_next(request)
    response.headers["X-Process-Time"] = str(time.time() - start_time)
    return response

@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    client_ip = request.client.host if request.client else "unknown"
    if not rate_limiter.is_allowed(client_ip):
        return JSONResponse(status_code=429, content={"error": "Too many requests"})
    return await call_next(request)

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception(f"Unhandled exception: {exc}")
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "detail": str(exc), "timestamp": datetime.now().isoformat()}
    )

# ============ 工具函数 ============
def read_json(path: Path, default=None) -> Any:
    try:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        logger.warning(f"读取 JSON 失败 {path}: {e}")
    return default

def read_text_tail(path: Path, lines: int = 100) -> str:
    try:
        if not path.exists():
            return ""
        result = subprocess.run(
            ["tail", "-n", str(lines), str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="ignore"
        )
        return result.stdout
    except Exception:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                return "\n".join(f.readlines()[-lines:])
        except Exception as e:
            return ""

def get_python_processes() -> List[Dict]:
    processes = []
    try:
        for proc in psutil.process_iter(["pid", "name", "cmdline", "create_time", "cpu_percent", "memory_percent"]):
            if proc.info["name"] and "python" in proc.info["name"].lower():
                cmdline = " ".join(proc.info["cmdline"] or [])
                processes.append({
                    "pid": proc.info["pid"],
                    "name": proc.info["name"],
                    "cmdline": cmdline,
                    "create_time": datetime.fromtimestamp(proc.info["create_time"]).isoformat() if proc.info["create_time"] else None,
                    "cpu_percent": proc.info["cpu_percent"] or 0,
                    "memory_percent": round(proc.info["memory_percent"] or 0, 2),
                })
    except Exception:
        pass
    return processes

def get_windows_services() -> List[Dict]:
    services = []
    try:
        for svc_name in ['OpenClaw-NewsCollector', 'OpenClaw-NewsAnalyzer']:
            result = subprocess.run(
                ['sc', 'query', svc_name],
                capture_output=True, text=True, encoding="utf-8", errors="ignore"
            )
            status = "running" if "RUNNING" in result.stdout else "stopped"
            services.append({"name": svc_name, "status": status})
    except Exception:
        pass
    return services

# ============ 文件变化监控 ============
class FileWatcher:
    """轻量级文件变化监控（无需 watchdog 依赖）"""
    def __init__(self):
        self._watched: Dict[str, float] = {}
        self._lock = threading.Lock()
    
    def check_changes(self, paths: List[Path]) -> Dict[str, bool]:
        changes = {}
        with self._lock:
            for p in paths:
                key = str(p)
                try:
                    mtime = p.stat().st_mtime if p.exists() else 0
                    last = self._watched.get(key, 0)
                    changes[key] = mtime > last
                    self._watched[key] = mtime
                except Exception:
                    changes[key] = False
        return changes

file_watcher = FileWatcher()

# ============ API 路由 ============

@app.get("/api/health")
@cached(ttl=5)
def health_check():
    try:
        with get_db() as conn:
            conn.execute("SELECT 1")
        db_ok = True
    except Exception:
        db_ok = False
    return {
        "status": "healthy" if db_ok else "degraded",
        "timestamp": datetime.now().isoformat(),
        "version": "2.0.0-embedded",
        "uptime_seconds": time.time() - START_TIME,
        "checks": {
            "database": "pass" if db_ok else "fail",
            "disk_d": "pass" if psutil.disk_usage("D:/").percent < 90 else "warn" if os.path.exists("D:/") else "skip",
            "memory": "pass" if psutil.virtual_memory().percent < 90 else "warn",
        }
    }

@app.get("/api/dashboard/summary")
@cached(ttl=10)
def dashboard_summary():
    try:
        with get_db() as conn:
            total_tasks = query_one(conn, "SELECT COUNT(*) as cnt FROM heartbeat_tasks") or {"cnt": 0}
            total_decisions = query_one(conn, "SELECT COUNT(*) as cnt FROM decisions") or {"cnt": 0}
            total_api_calls = query_one(conn, "SELECT COUNT(*) as cnt FROM api_call_records WHERE date = ?", (datetime.now().strftime("%Y-%m-%d"),)) or {"cnt": 0}
            total_errors = query_one(conn, "SELECT COUNT(*) as cnt FROM error_log WHERE date = ?", (datetime.now().strftime("%Y-%m-%d"),)) or {"cnt": 0}
            
            recent_heartbeat = query_all(conn, """
                SELECT name, interval_minutes, priority, enabled, created_at, updated_at
                FROM heartbeat_tasks
                ORDER BY updated_at DESC LIMIT 10
            """)
            
            api_health = query_all(conn, """
                SELECT api_provider, api_name, status, last_call_ts, 
                       CAST(success_calls AS REAL) / NULLIF(total_calls, 0) as success_rate,
                       avg_duration_ms, total_calls, error_calls, timeout_calls
                FROM api_health_status
                ORDER BY last_call_ts DESC LIMIT 20
            """)
            
            news_today = query_one(conn, "SELECT COUNT(*) as cnt FROM news_records WHERE date(publish_time) = ?", (datetime.now().strftime("%Y-%m-%d"),)) or {"cnt": 0}
            holdings = {"cnt": l2_fetchone(
                "SELECT COUNT(*) FROM current_positions WHERE quantity>0"
            )[0]}
            queue_count = query_one(conn, "SELECT COUNT(*) as cnt FROM message_queue WHERE status = 'pending'") or {"cnt": 0}
            
            circuit_state = read_json(WORKSPACE / "memory" / "circuit_state.json", {"state": "unknown"})
            
            cpu_percent = psutil.cpu_percent(interval=0.5)
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage("D:/") if os.path.exists("D:/") else psutil.disk_usage("C:/")
            
            cost_today = query_one(conn, """
                SELECT SUM(estimated_cost_usd) as cost FROM daily_api_cost WHERE date = ?
            """, (datetime.now().strftime("%Y-%m-%d"),)) or {"cost": 0}
            
            pnl = {"total_cost": l2_fetchone(
                "SELECT COALESCE(SUM(cost_price*quantity),0) "
                "FROM current_positions WHERE quantity>0"
            )[0]}
            
        return {
            "timestamp": datetime.now().isoformat(),
            "stats": {
                "total_tasks": total_tasks["cnt"],
                "total_decisions": total_decisions["cnt"],
                "api_calls_today": total_api_calls["cnt"],
                "errors_today": total_errors["cnt"],
                "news_today": news_today["cnt"],
                "active_holdings": holdings["cnt"],
                "pending_queue": queue_count["cnt"],
                "circuit_state": circuit_state.get("state", "unknown"),
                "api_cost_today_usd": round(cost_today.get("cost") or 0, 4),
                "total_cost": round(pnl.get("total_cost") or 0, 2),
            },
            "system": {
                "cpu_percent": cpu_percent,
                "memory_percent": memory.percent,
                "memory_used_gb": round(memory.used / (1024**3), 2),
                "memory_total_gb": round(memory.total / (1024**3), 2),
                "disk_percent": disk.percent,
                "disk_used_gb": round(disk.used / (1024**3), 2),
                "disk_total_gb": round(disk.total / (1024**3), 2),
            },
            "recent_heartbeat": recent_heartbeat,
            "api_health": api_health,
        }
    except Exception as e:
        logger.exception("dashboard_summary error")
        return {"error": str(e), "timestamp": datetime.now().isoformat()}

@app.get("/api/agents/status")
@cached(ttl=10)
def agents_status():
    try:
        agents_config = read_json(OPENCLAW_ROOT / "agents" / "config.json", {"agents": []})
        processes = get_python_processes()
        windows_services = get_windows_services()
        
        # 常驻服务进程
        resident_keywords = {
            "l2_nats": "L2 NATS 数据接收",
            "news_analyzer": "新闻分析器",
            "news_collector": "新闻采集器",
            "service_watchdog": "服务看门狗",
            "monitor_server": "监控服务",
        }
        
        resident_services = []
        for p in processes:
            for kw, label in resident_keywords.items():
                if kw in p["cmdline"]:
                    resident_services.append({**p, "service_label": label})
                    break
        
        # Agent 状态分析
        agent_statuses = []
        for agent in agents_config.get("agents", []):
            agent_id = agent.get("id", "")
            is_daemon = agent.get("daemon", False)
            
            # 搜索进程（多种匹配模式）
            matched = []
            search_terms = [
                agent_id.replace("-", "_"),
                agent_id,
                agent.get("name", "").replace("Agent", "").strip(),
            ]
            for p in processes:
                for term in search_terms:
                    if term and term in p["cmdline"]:
                        matched.append(p)
                        break
            
            # 推断状态
            if matched:
                status = "running"
                status_detail = f"PID {matched[0]['pid']}"
            elif is_daemon:
                status = "standby"
                status_detail = "守护模式，当前未执行"
            else:
                status = "idle"
                status_detail = "定时触发，当前未执行"
            
            agent_statuses.append({
                **agent,
                "status": status,
                "status_detail": status_detail,
                "processes": matched[:3],
                "pid_count": len(matched),
                "agent_type": "daemon" if is_daemon else "scheduled",
            })
        
        return {
            "timestamp": datetime.now().isoformat(),
            "agents": agent_statuses,
            "resident_services": resident_services,
            "windows_services": windows_services,
            "total_python_processes": len(processes),
        }
    except Exception as e:
        logger.exception("agents_status error")
        return {"error": str(e)}

# 其余 API 与之前网关保持一致，为节省空间复用相同实现...
# 由于篇幅限制，此处包含所有原有 API 及新增 API

@app.get("/api/agents/tasks")
@cached(ttl=15)
def agents_tasks(limit: int = 50):
    try:
        with get_db() as conn:
            tasks = query_all(conn, """
                SELECT id, service_name as agent_name, level as task_type, message as result_summary, details as error_msg, created_at as start_time
                FROM service_logs
                ORDER BY created_at DESC LIMIT ?
            """, (limit,))
        return {"tasks": tasks, "count": len(tasks)}
    except Exception as e:
        return {"error": str(e), "tasks": []}

@app.get("/api/heartbeat/tasks")
@cached(ttl=15)
def heartbeat_tasks():
    try:
        with get_db() as conn:
            tasks = query_all(conn, """
                SELECT name, interval_minutes, priority, enabled, created_at, updated_at
                FROM heartbeat_tasks
                ORDER BY priority ASC, name ASC
            """)
        return {"tasks": tasks, "count": len(tasks)}
    except Exception as e:
        return {"error": str(e), "tasks": []}

@app.get("/api/heartbeat/history")
@cached(ttl=15)
def heartbeat_history(task_name: Optional[str] = None, limit: int = 100):
    try:
        with get_db() as conn:
            if task_name:
                history = query_all(conn, """
                    SELECT task_name, status, started_at as start_time, ended_at as end_time, duration_ms, error as error_msg, metadata
                    FROM heartbeat_history
                    WHERE task_name = ?
                    ORDER BY started_at DESC LIMIT ?
                """, (task_name, limit))
            else:
                history = query_all(conn, """
                    SELECT task_name, status, started_at as start_time, ended_at as end_time, duration_ms, error as error_msg, metadata
                    FROM heartbeat_history
                    ORDER BY started_at DESC LIMIT ?
                """, (limit,))
        return {"history": history, "count": len(history)}
    except Exception as e:
        return {"error": str(e), "history": []}

@app.get("/api/api-health/status")
@cached(ttl=15)
def api_health_status():
    try:
        with get_db() as conn:
            status = query_all(conn, """
                SELECT api_provider, api_name, status, last_call_ts as last_check,
                       CAST(success_calls AS REAL) / NULLIF(total_calls, 0) as success_rate,
                       avg_duration_ms, total_calls, error_calls, timeout_calls
                FROM api_health_status
                ORDER BY api_provider, api_name
            """)
            hourly = query_all(conn, """
                SELECT strftime('%H', ts) as hour, status, COUNT(*) as cnt
                FROM api_call_records
                WHERE date = ?
                GROUP BY hour, status
                ORDER BY hour
            """, (datetime.now().strftime("%Y-%m-%d"),))
        return {"status": status, "hourly_trend": hourly, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e), "status": [], "hourly_trend": []}

@app.get("/api/api-health/records")
@cached(ttl=15)
def api_health_records(provider: Optional[str] = None, limit: int = 100):
    try:
        with get_db() as conn:
            if provider:
                records = query_all(conn, """
                    SELECT ts, api_provider, api_name, status, duration_ms, error_msg, source
                    FROM api_call_records
                    WHERE api_provider = ?
                    ORDER BY ts DESC LIMIT ?
                """, (provider, limit))
            else:
                records = query_all(conn, """
                    SELECT ts, api_provider, api_name, status, duration_ms, error_msg, source
                    FROM api_call_records
                    ORDER BY ts DESC LIMIT ?
                """, (limit,))
        return {"records": records, "count": len(records)}
    except Exception as e:
        return {"error": str(e), "records": []}

@app.get("/api/circuit-breaker/state")
@cached(ttl=10)
def circuit_breaker_state():
    try:
        state = read_json(WORKSPACE / "memory" / "circuit_state.json", {"state": "unknown"})
        with get_db() as conn:
            logs = query_all(conn, """
                SELECT timestamp as ts, component as event_type, reason as details, auto_recovered, recovered_at
                FROM circuit_breaker_log
                ORDER BY timestamp DESC LIMIT 20
            """)
            metrics = query_all(conn, """
                SELECT timestamp as ts, metric_type as dimension, metric_name, metric_value as score, threshold_value as threshold, status
                FROM guardian_metrics
                ORDER BY timestamp DESC LIMIT 50
            """)
        return {"state": state, "logs": logs, "metrics": metrics, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/backtest/summary")
@cached(ttl=30)
def backtest_summary():
    try:
        with get_db() as conn:
            summary = query_one(conn, """
                SELECT COUNT(*) as total,
                    AVG(CASE WHEN direction_correct = 1 THEN 1.0 ELSE 0 END) as direction_accuracy,
                    AVG(next_day_return) as avg_return
                FROM strategy_backtest
            """)
            recent = query_all(conn, """
                SELECT trade_date as date, code as stock_code, name, five_total as score, next_day_return as actual_return, direction_correct
                FROM strategy_backtest
                ORDER BY trade_date DESC LIMIT 30
            """)
            pattern_stats = query_all(conn, """
                SELECT strategy_type as pattern_name, win_trades as win_count, loss_trades as lose_count, win_rate, avg_profit_pct as avg_return
                FROM strategy_stats
                ORDER BY win_rate DESC LIMIT 20
            """)
        return {"summary": summary, "recent_backtests": recent, "pattern_stats": pattern_stats, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/news/status")
@cached(ttl=15)
def news_status():
    try:
        with get_db() as conn:
            today = datetime.now().strftime("%Y-%m-%d")
            total_today = query_one(conn, "SELECT COUNT(*) as cnt FROM news_records WHERE date(publish_time) = ?", (today,)) or {"cnt": 0}
            total_unpushed = query_one(conn, "SELECT COUNT(*) as cnt FROM news_records WHERE is_pushed = 0") or {"cnt": 0}
            sources = query_all(conn, """
                SELECT source, COUNT(*) as cnt
                FROM news_records
                WHERE date(publish_time) = ?
                GROUP BY source
                ORDER BY cnt DESC
            """, (today,))
            recent_news = query_all(conn, """
                SELECT title, source, sentiment, publish_time, related_stocks as stock_codes, related_sectors as sector
                FROM news_records
                ORDER BY publish_time DESC LIMIT 20
            """)
            crawl_state = query_all(conn, """
                SELECT date as source, start_time as last_crawl_time, 
                       CASE WHEN end_time IS NOT NULL THEN 'ok' ELSE 'running' END as status,
                       stored_count as article_count
                FROM news_crawl_state
                ORDER BY start_time DESC LIMIT 10
            """)
        return {"today_count": total_today["cnt"], "unpushed_count": total_unpushed["cnt"], "sources": sources, "recent_news": recent_news, "crawl_state": crawl_state, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/level2/status")
@cached(ttl=15)
def level2_status():
    try:
        with get_db() as conn:
            flow = l2_fetchall("""
                SELECT code as stock_code, 
                       (buy_turnover_0 + buy_turnover_1 + buy_turnover_2 + buy_turnover_3) as main_inflow,
                       (sell_turnover_0 + sell_turnover_1 + sell_turnover_2 + sell_turnover_3) as retail_inflow,
                       trade_time as ts
                FROM l2_flow
                ORDER BY trade_time DESC LIMIT 20
            """)
        snapshot = get_subscription_snapshot()
        subs = [{"stock_code": code, "name": "", "subscribed_at": snapshot.updated_at, "status": 1} for code in snapshot.stocks]
        nats_subs = [{"subject": code, "name": "", "subscribed_at": snapshot.updated_at, "status": 1} for code in snapshot.stocks]
        recent_trans = {"cnt": l2_fetchone("SELECT COUNT(*) FROM l2_trans WHERE created_at >= now()-INTERVAL '1 hour'")[0]}
        recent_orders = {"cnt": l2_fetchone("SELECT COUNT(*) FROM l2_order WHERE created_at >= now()-INTERVAL '1 hour'")[0]}
        return {"subscriptions": subs, "recent_trans_1h": recent_trans["cnt"], "recent_orders_1h": recent_orders["cnt"], "flow": flow, "nats": nats_subs, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/logs/recent")
@cached(ttl=10)
def logs_recent(service: str = "all", lines: int = 100):
    log_files = {
        "all": None,
        "alert": LOG_DIR / "alert_service.log",
        "mq": LOG_DIR / "mq_service.log",
        "news": LOG_DIR / "news_analyzer.log",
        "l2": LOG_DIR / "l2_nats_service.log",
        "monitor": LOG_DIR / "kiro_monitor.log",
        "midday": LOG_DIR / "midday_service.log",
        "closing": LOG_DIR / "closing_service.log",
        "gateway": LOG_DIR / "monitor_service.log",
    }
    try:
        if service == "all":
            all_logs = []
            for name, path in log_files.items():
                if name == "all" or not path or not path.exists():
                    continue
                content = read_text_tail(path, lines=20)
                all_logs.append({"service": name, "content": content})
            return {"logs": all_logs, "service": service}
        else:
            path = log_files.get(service)
            if path and path.exists():
                content = read_text_tail(path, lines=lines)
                return {"content": content, "service": service}
            return {"content": "", "service": service, "error": "Log file not found"}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/system/info")
@cached(ttl=5)
def system_info():
    try:
        cpu_percent = psutil.cpu_percent(interval=0.5)
        memory = psutil.virtual_memory()
        disk_d = psutil.disk_usage("D:/") if os.path.exists("D:/") else None
        disk_c = psutil.disk_usage("C:/")
        processes = get_python_processes()
        db_size = DB_PATH.stat().st_size if DB_PATH.exists() else 0
        net_io = psutil.net_io_counters()
        return {
            "timestamp": datetime.now().isoformat(),
            "cpu": {"percent": cpu_percent, "count": psutil.cpu_count(), "freq_mhz": psutil.cpu_freq().current if psutil.cpu_freq() else None, "per_cpu": psutil.cpu_percent(percpu=True)},
            "memory": {"total_gb": round(memory.total / (1024**3), 2), "available_gb": round(memory.available / (1024**3), 2), "used_gb": round(memory.used / (1024**3), 2), "percent": memory.percent},
            "disk": {"c": {"total_gb": round(disk_c.total / (1024**3), 2), "percent": disk_c.percent}, "d": {"total_gb": round(disk_d.total / (1024**3), 2), "percent": disk_d.percent} if disk_d else None},
            "network": {"sent_mb": round(net_io.bytes_sent / (1024**2), 2), "recv_mb": round(net_io.bytes_recv / (1024**2), 2)},
            "python_processes": len(processes),
            "db_size_mb": round(db_size / (1024**2), 2),
            "db_path": str(DB_PATH),
        }
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/five-dimension/latest")
@cached(ttl=30)
def five_dimension_latest():
    try:
        with get_db() as conn:
            latest = query_all(conn, """
                SELECT date, code as stock_code, name, strategy, score, pct_chg, result_1d, result_3d, result_5d
                FROM stock_picks
                ORDER BY date DESC LIMIT 20
            """)
            daily_avg = query_all(conn, """
                SELECT date(trade_date) as day,
                       AVG(five_technical) as technical,
                       AVG(five_fund) as fund,
                       AVG(five_sector) as sector,
                       AVG(five_market) as market,
                       AVG(five_sentiment) as sentiment,
                       AVG(five_total) as total
                FROM strategy_backtest
                WHERE trade_date >= date('now', '-7 days')
                GROUP BY day
                ORDER BY day
            """)
        return {"latest": latest, "daily_trend": daily_avg, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/database/tables")
@cached(ttl=60)
def database_tables():
    try:
        with get_db() as conn:
            tables = query_all(conn, "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
            result = []
            for t in tables:
                name = t["name"]
                try:
                    count = query_one(conn, f"SELECT COUNT(*) as cnt FROM [{name}]") or {"cnt": 0}
                    size_info = query_all(conn, f"PRAGMA table_info([{name}])")
                    result.append({"name": name, "row_count": count["cnt"], "column_count": len(size_info)})
                except Exception:
                    result.append({"name": name, "row_count": 0, "column_count": 0})
        return {"tables": result, "db_path": str(DB_PATH)}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/queue/status")
@cached(ttl=15)
def queue_status():
    try:
        with get_db() as conn:
            pending = query_all(conn, """
                SELECT id, channel as queue_name, message as payload, 0 as priority, created_at, retry_count
                FROM message_queue
                WHERE status = 'pending'
                ORDER BY created_at ASC
                LIMIT 50
            """)
            stats = query_all(conn, """
                SELECT channel as queue_name, status, COUNT(*) as cnt
                FROM message_queue
                GROUP BY channel, status
            """)
        return {"pending": pending, "stats": stats, "pending_count": len(pending), "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/guardian/status")
@cached(ttl=15)
def guardian_status():
    try:
        with get_db() as conn:
            alerts = query_all(conn, """
                SELECT timestamp as ts, alert_type, alert_level as severity, message, component as stock_code, resolved as details
                FROM guardian_alerts
                ORDER BY timestamp DESC LIMIT 30
            """)
            metrics = query_all(conn, """
                SELECT timestamp as ts, operation_name as metric_name, response_time_ms as value, accuracy_score as threshold, 
                       CASE WHEN success = 1 THEN 'normal' ELSE 'alert' END as status
                FROM performance_logs
                ORDER BY timestamp DESC LIMIT 50
            """)
        return {"alerts": alerts, "metrics": metrics, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

# ============ 新增关键监控 API ============

@app.get("/api/cost/summary")
@cached(ttl=60)
def cost_summary():
    try:
        with get_db() as conn:
            today = datetime.now().strftime("%Y-%m-%d")
            today_cost = query_one(conn, """
                SELECT SUM(estimated_cost_usd) as cost, SUM(total_tokens) as tokens,
                       SUM(input_tokens) as input_tokens, SUM(output_tokens) as output_tokens
                FROM daily_api_cost WHERE date = ?
            """, (today,)) or {"cost": 0, "tokens": 0, "input_tokens": 0, "output_tokens": 0}
            weekly = query_all(conn, """
                SELECT date, SUM(estimated_cost_usd) as cost, SUM(total_tokens) as tokens
                FROM daily_api_cost
                WHERE date >= date('now', '-7 days')
                GROUP BY date
                ORDER BY date
            """)
            balance = query_one(conn, "SELECT balance_cny, last_topup_date, last_topup_amount FROM api_balance WHERE id = 1")
            model_dist = query_all(conn, """
                SELECT model, SUM(estimated_cost_usd) as cost, COUNT(*) as days
                FROM daily_api_cost
                WHERE date >= date('now', '-30 days')
                GROUP BY model
            """)
        return {"today": today_cost, "weekly_trend": weekly, "balance": balance, "model_distribution": model_dist, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/portfolio/holdings")
@cached(ttl=15)
def portfolio_holdings():
    try:
        holdings = l2_fetchall("""
            SELECT code,name,quantity AS shares,cost_price,stop_loss,
                   NULL::double precision AS add_pos,
                   NULL::double precision AS reduce_pos,updated_at
            FROM current_positions WHERE quantity>0
            ORDER BY updated_at DESC
        """)
        summary_row = l2_fetchone("""
            SELECT COUNT(*),COALESCE(SUM(quantity*cost_price),0),
                   COALESCE(SUM(quantity),0)
            FROM current_positions WHERE quantity>0
        """)
        summary = {
            "count": summary_row[0],
            "total_cost": float(summary_row[1] or 0),
            "total_shares": summary_row[2],
        }
        with get_db() as conn:
            trades = query_all(conn, """
                SELECT created_at as ts, ts_code as code, entry_price, exit_price, 
                       profit_amount as pnl, profit_pct, holding_days, result_type
                FROM trade_results
                ORDER BY created_at DESC LIMIT 50
            """)
        return {"holdings": holdings, "summary": summary, "recent_trades": trades, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/healthcheck/report")
@cached(ttl=60)
def healthcheck_report():
    try:
        windows_services = get_windows_services()
        with get_db() as conn:
            db_size = DB_PATH.stat().st_size / 1e9 if DB_PATH.exists() else 0
            holdings_count = {"cnt": l2_fetchone(
                "SELECT COUNT(*) FROM current_positions "
                "WHERE owner='default' AND quantity>0"
            )[0]}
        l2_order_row = l2_fetchone("SELECT MAX(trade_date) FROM l2_order")
        l2_order = {"max_date": str(l2_order_row[0]) if l2_order_row and l2_order_row[0] else None}
        l2_flow_row = l2_fetchone("SELECT MAX(trade_date) FROM l2_flow")
        l2_flow = {"max_date": str(l2_flow_row[0]) if l2_flow_row and l2_flow_row[0] else None}
        mem = psutil.virtual_memory()
        disk_d = psutil.disk_usage("D:/") if os.path.exists("D:/") else None
        disk_e = psutil.disk_usage("E:/") if os.path.exists("E:/") else None
        core_modules = [
            {"name": "core/k26_engine.py", "exists": (WORKSPACE / "core/k26_engine.py").exists()},
            {"name": "core/breakout_scanner.py", "exists": (WORKSPACE / "core/breakout_scanner.py").exists()},
            {"name": "core/daily_healthcheck.py", "exists": (WORKSPACE / "core/daily_healthcheck.py").exists()},
            {"name": "workflow/circuit_breaker.py", "exists": (WORKSPACE / "workflow/circuit_breaker.py").exists()},
            {"name": "services/monitor/monitor_server.py", "exists": (WORKSPACE / "services/monitor/monitor_server.py").exists()},
        ]
        webhook_ok = (WORKSPACE / "config" / "feishu.json").exists()
        return {
            "timestamp": datetime.now().isoformat(),
            "windows_services": windows_services,
            "database": {"path": str(DB_PATH), "size_gb": round(db_size, 2), "l2_order_latest": l2_order.get("max_date") if l2_order else None, "l2_flow_latest": l2_flow.get("max_date") if l2_flow else None, "holdings_count": holdings_count.get("cnt") if holdings_count else 0},
            "system": {"memory_percent": mem.percent, "memory_used_gb": round(mem.used / 1e9, 2), "d_disk_percent": disk_d.percent if disk_d else None, "e_disk_percent": disk_e.percent if disk_e else None},
            "core_modules": core_modules,
            "webhook_ok": webhook_ok,
        }
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/market/sentiment")
@cached(ttl=60)
def market_sentiment():
    try:
        with get_db() as conn:
            latest_sentiment = query_one(conn, """
                SELECT date, overall_sentiment, fear_greed_index, up_count, down_count, limit_up_count, limit_down_count
                FROM daily_sentiment
                ORDER BY date DESC LIMIT 1
            """)
            trend = query_all(conn, """
                SELECT date, overall_sentiment, fear_greed_index, limit_up_count, limit_down_count
                FROM daily_sentiment
                WHERE date >= date('now', '-7 days')
                ORDER BY date
            """)
        market_state = read_json(WORKSPACE / "memory" / "market_state.json", {})
        return {"latest": latest_sentiment, "trend": trend, "market_state": market_state, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/market/sectors")
@cached(ttl=60)
def market_sectors():
    try:
        with get_db() as conn:
            sectors = query_all(conn, """
                SELECT sector_name, heat_score, rank_change, trend, leading_stocks, updated_at
                FROM sector_analysis
                ORDER BY heat_score DESC LIMIT 20
            """)
            rotation = query_all(conn, """
                SELECT cycle_stage, dominant_sector, emerging_sectors, fading_sectors, rotation_strength, detected_at
                FROM sector_rotation_status
                ORDER BY detected_at DESC LIMIT 10
            """)
        return {"sectors": sectors, "rotation": rotation, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/alerts/history")
@cached(ttl=30)
def alerts_history():
    try:
        stock_alerts = read_json(WORKSPACE / "memory" / "stock-alerts.json", [])
        monitor_state = read_json(WORKSPACE / "memory" / "stock-monitor-state.json", {})
        with get_db() as conn:
            db_alerts = query_all(conn, """
                SELECT ts, alert_type, stock_code, stock_name, trigger_value, threshold, message
                FROM intraday_alerts
                ORDER BY ts DESC LIMIT 50
            """)
        return {"stock_alerts": stock_alerts, "monitor_state": monitor_state, "db_alerts": db_alerts, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/decisions/history")
@cached(ttl=30)
def decisions_history():
    try:
        with get_db() as conn:
            decisions = query_all(conn, """
                SELECT ts, code, name, action, price, score, reason, strategy, verified, result_1d, result_3d, result_5d, result_pnl
                FROM decisions
                ORDER BY ts DESC LIMIT 50
            """)
            stats = query_one(conn, """
                SELECT COUNT(*) as total, SUM(CASE WHEN verified = 1 THEN 1 ELSE 0 END) as verified,
                       SUM(CASE WHEN result_pnl > 0 THEN 1 ELSE 0 END) as profitable, AVG(result_pnl) as avg_pnl
                FROM decisions
                WHERE ts >= datetime('now', '-30 days')
            """)
        return {"decisions": decisions, "stats": stats, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}


# ============ 新增数据展示 API ============

@app.get("/api/watchlist")
@cached(ttl=30)
def watchlist_data():
    try:
        stocks = l2_fetchall("""
            SELECT code,name,pool_type,added_date,is_active
            FROM watchlist ORDER BY pool_type,added_date DESC
        """)
        stats = l2_fetchall("""
            SELECT pool_type,COUNT(*) AS cnt
            FROM watchlist WHERE is_active=true GROUP BY pool_type
        """)
        return {"stocks": stocks, "stats": stats, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/stock-picks")
@cached(ttl=30)
def stock_picks_data():
    try:
        with get_db() as conn:
            today = datetime.now().strftime('%Y-%m-%d')
            picks = query_all(conn, """
                SELECT date, code, name, strategy, score, pct_chg, result_1d, result_3d, result_5d
                FROM stock_picks
                WHERE date >= date('now', '-7 days')
                ORDER BY date DESC, score DESC
                LIMIT 100
            """)
            perf = query_all(conn, """
                SELECT date, strategy, picks_count, hit_count, avg_return
                FROM strategy_perf
                WHERE date >= date('now', '-30 days')
                ORDER BY date DESC
            """)
        return {"picks": picks, "performance": perf, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/errors")
@cached(ttl=30)
def errors_data():
    try:
        with get_db() as conn:
            errors = query_all(conn, """
                SELECT ts, error_type, stock_code, stock_name, description, lesson, fixed, fix_action
                FROM error_log
                ORDER BY ts DESC LIMIT 50
            """)
            stats = query_all(conn, """
                SELECT error_type, COUNT(*) as cnt, SUM(CASE WHEN fixed=1 THEN 1 ELSE 0 END) as fixed_cnt
                FROM error_log
                GROUP BY error_type
            """)
        return {"errors": errors, "stats": stats, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/position-advice")
@cached(ttl=30)
def position_advice_data():
    try:
        holdings = l2_fetchall("""
            SELECT code,name,quantity AS shares,cost_price,stop_loss,
                   NULL::double precision AS add_pos,
                   NULL::double precision AS reduce_pos
            FROM current_positions WHERE quantity>0
        """)
        market_state = read_json(WORKSPACE / "memory" / "market_state.json", {})
        return {"holdings": holdings, "market_state": market_state, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/push-log")
@cached(ttl=30)
def push_log_data():
    try:
        with get_db() as conn:
            logs = query_all(conn, """
                SELECT channel_type, msg_type, title, content_preview, success, sent_at
                FROM push_history
                ORDER BY sent_at DESC LIMIT 50
            """)
            news_logs = query_all(conn, """
                SELECT news_id, target_id, pushed_at, success
                FROM news_push_log
                ORDER BY pushed_at DESC LIMIT 50
            """)
        return {"push_history": logs, "news_push": news_logs, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/config")
@cached(ttl=60)
def config_data():
    try:
        configs = l2_fetchall("""
            SELECT key,value,description,updated_at
            FROM system_config ORDER BY key
        """)
        return {"configs": configs, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/facts")
@cached(ttl=60)
def facts_data():
    try:
        with get_db() as conn:
            facts = query_all(conn, """
                SELECT entity_type, entity_id, fact_type, fact_value, confidence, source, created_at
                FROM facts
                ORDER BY created_at DESC LIMIT 100
            """)
            stats = query_all(conn, """
                SELECT entity_type, COUNT(*) as cnt, AVG(confidence) as avg_conf
                FROM facts GROUP BY entity_type
            """)
        return {"facts": facts, "stats": stats, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/scoring-history")
@cached(ttl=60)
def scoring_history_data():
    try:
        with get_db() as conn:
            history = query_all(conn, """
                SELECT adjust_date, reason, old_params, new_params, triggered_by, performance_improvement
                FROM scoring_adjustments
                ORDER BY adjust_date DESC LIMIT 50
            """)
        return {"history": history, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/l2-detail")
@cached(ttl=10)
def l2_detail_data(stock: str = "", limit: int = 100):
    try:
        big_orders = l2_fetchall("""
            SELECT code,bs_flag AS bs,trade_price AS price,trade_volume AS volume,
                   trade_price*trade_volume AS amount,trade_time
            FROM l2_trans
            WHERE code=%s AND trade_price*trade_volume>=1000000
            ORDER BY created_at DESC LIMIT %s
        """, (stock, limit))
        summary_row = l2_fetchone("""
            SELECT COUNT(*),
                   COALESCE(SUM(trade_price*trade_volume) FILTER (WHERE bs_flag='B'),0),
                   COALESCE(SUM(trade_price*trade_volume) FILTER (WHERE bs_flag='S'),0)
            FROM l2_trans WHERE code=%s AND trade_date=CURRENT_DATE
        """, (stock,))
        summary = {"total": summary_row[0], "buy_amount": float(summary_row[1]), "sell_amount": float(summary_row[2])}
        return {"big_orders": big_orders, "summary": summary, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/k26")
@cached(ttl=30)
def k26_data():
    try:
        with get_db() as conn:
            decisions = query_all(conn, """
                SELECT ts, code, name, action, price, score, reason, strategy
                FROM decisions
                WHERE strategy LIKE '%k26%' OR reason LIKE '%做T%' OR reason LIKE '%T%'
                ORDER BY ts DESC LIMIT 50
            """)
        return {"decisions": decisions, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}



# ============ 写操作 API（Dashboard 控制能力）============

@app.post("/api/config/update")
def update_config(item: dict):
    try:
        key = item.get("key")
        value = item.get("value")
        if not key or value is None:
            return {"error": "key and value required"}
        from core.business_config import set as set_business_config
        set_business_config(key, value)
        return {"success": True, "key": key, "value": value}
    except Exception as e:
        return {"error": str(e)}

@app.post("/api/watchlist/add")
def watchlist_add(item: dict):
    try:
        code = item.get("code")
        name = item.get("name", "")
        pool_type = item.get("pool_type", "monitor")
        if not code:
            return {"error": "code required"}
        from core.db.watchlist import add_to_watchlist
        add_to_watchlist(code, name, pool_type)
        return {"success": True, "code": code}
    except Exception as e:
        return {"error": str(e)}

@app.post("/api/watchlist/remove")
def watchlist_remove(item: dict):
    try:
        code = item.get("code")
        if not code:
            return {"error": "code required"}
        from core.db.watchlist import remove_from_watchlist
        remove_from_watchlist(code)
        return {"success": True, "code": code}
    except Exception as e:
        return {"error": str(e)}

@app.post("/api/errors/fix")
def errors_fix(item: dict):
    try:
        error_id = item.get("id")
        fix_action = item.get("fix_action", "")
        if not error_id:
            return {"error": "id required"}
        with get_db() as conn:
            conn.execute("""
                UPDATE error_log SET fixed=1, fix_action=?, ts=datetime('now','localtime')
                WHERE id=?
            """, (fix_action, error_id))
            conn.commit()
        return {"success": True, "id": error_id}
    except Exception as e:
        return {"error": str(e)}

@app.post("/api/alerts/acknowledge")
def alerts_acknowledge(item: dict):
    try:
        alert_id = item.get("id")
        if not alert_id:
            return {"error": "id required"}
        with get_db() as conn:
            conn.execute("UPDATE intraday_alerts SET acknowledged=1 WHERE id=?", (alert_id,))
            conn.commit()
        return {"success": True, "id": alert_id}
    except Exception as e:
        return {"error": str(e)}

@app.post("/api/tasks/trigger")
def tasks_trigger(item: dict):
    try:
        task_name = item.get("task_name")
        if not task_name:
            return {"error": "task_name required"}
        # 模拟触发：写入 heartbeat_history 一条新记录
        with get_db() as conn:
            conn.execute("""
                INSERT INTO heartbeat_history (task_name, started_at, status, result)
                VALUES (?, datetime('now','localtime'), 'running', 'manually triggered from dashboard')
            """, (task_name,))
            conn.commit()
        return {"success": True, "task_name": task_name}
    except Exception as e:
        return {"error": str(e)}

@app.post("/api/services/restart")
def services_restart(item: dict):
    try:
        service_name = item.get("service_name")
        if not service_name:
            return {"error": "service_name required"}
        # Windows 服务重启（模拟）
        import subprocess
        result = subprocess.run(["sc", "query", service_name], capture_output=True, text=True, shell=True)
        if result.returncode != 0:
            return {"error": f"Service {service_name} not found or query failed"}
        # 这里不实际重启，避免误操作。返回当前状态即可
        return {"success": True, "service_name": service_name, "note": "Query successful. Restart not executed for safety. Use Windows Services manually."}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/memory/files")
@cached(ttl=30)
def memory_files():
    try:
        mem_dir = WORKSPACE / "memory"
        files = []
        if mem_dir.exists():
            for f in sorted(mem_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                if f.is_file():
                    size_kb = f.stat().st_size / 1024
                    try:
                        content = f.read_text(encoding="utf-8", errors="ignore")[:2000]
                    except:
                        content = "[binary or unreadable]"
                    files.append({
                        "name": f.name,
                        "size_kb": round(size_kb, 2),
                        "mtime": datetime.fromtimestamp(f.stat().st_mtime).isoformat(),
                        "content_preview": content[:500],
                    })
        return {"files": files, "count": len(files), "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

# ============ 实时数据流 API ============

@app.get("/api/realtime/l2-counts")
@cached(ttl=2)
def realtime_l2_counts():
    """L2 实时计数（2秒缓存）"""
    try:
        trans_1m = {"cnt": l2_fetchone("SELECT COUNT(*) FROM l2_trans WHERE created_at>=now()-INTERVAL '1 minute'")[0]}
        orders_1m = {"cnt": l2_fetchone("SELECT COUNT(*) FROM l2_order WHERE created_at>=now()-INTERVAL '1 minute'")[0]}
        trans_total = {"cnt": l2_fetchone("SELECT COUNT(*) FROM l2_trans WHERE trade_date=CURRENT_DATE")[0]}
        return {"trans_1m": trans_1m["cnt"], "orders_1m": orders_1m["cnt"], "trans_today": trans_total["cnt"], "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/realtime/queue-length")
@cached(ttl=2)
def realtime_queue_length():
    """消息队列实时长度"""
    try:
        with get_db() as conn:
            pending = query_one(conn, "SELECT COUNT(*) as cnt FROM message_queue WHERE status = 'pending'") or {"cnt": 0}
            failed = query_one(conn, "SELECT COUNT(*) as cnt FROM message_queue WHERE status = 'failed'") or {"cnt": 0}
        return {"pending": pending["cnt"], "failed": failed["cnt"], "timestamp": datetime.now().isoformat()}
    except Exception as e:
        return {"error": str(e)}

# ============ WebSocket ============

class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []
        self._lock = asyncio.Lock()
    
    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        async with self._lock:
            self.active_connections.append(websocket)
        logger.info(f"WebSocket connected. Total: {len(self.active_connections)}")
    
    async def disconnect(self, websocket: WebSocket):
        async with self._lock:
            if websocket in self.active_connections:
                self.active_connections.remove(websocket)
    
    async def broadcast(self, message: Dict):
        async with self._lock:
            disconnected = []
            for conn in self.active_connections:
                try:
                    await conn.send_json(message)
                except Exception:
                    disconnected.append(conn)
            for conn in disconnected:
                if conn in self.active_connections:
                    self.active_connections.remove(conn)

manager = ConnectionManager()

async def background_publisher():
    while True:
        try:
            await asyncio.sleep(5)
            cpu_percent = psutil.cpu_percent(interval=0.5)
            memory = psutil.virtual_memory()
            processes = get_python_processes()
            circuit = read_json(WORKSPACE / "memory" / "circuit_state.json", {"state": "unknown"})
            heartbeat = read_json(WORKSPACE / "memory" / "heartbeat-state.json", {})
            
            # 文件变化检测
            watch_files = [
                WORKSPACE / "memory" / "circuit_state.json",
                WORKSPACE / "memory" / "heartbeat-state.json",
                WORKSPACE / "memory" / "market_state.json",
            ]
            changes = file_watcher.check_changes(watch_files)
            
            payload = {
                "type": "realtime_update",
                "timestamp": datetime.now().isoformat(),
                "data": {
                    "cpu_percent": cpu_percent,
                    "memory_percent": memory.percent,
                    "python_processes": len(processes),
                    "circuit_state": circuit.get("state", "unknown"),
                    "heartbeat_state": heartbeat,
                    "file_changes": {k: v for k, v in changes.items() if v},
                }
            }
            await manager.broadcast(payload)
        except Exception as e:
            logger.warning(f"Background publisher error: {e}")
            await asyncio.sleep(5)

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            try:
                msg = json.loads(data)
                if msg.get("action") == "ping":
                    await websocket.send_json({"type": "pong", "timestamp": datetime.now().isoformat()})
                elif msg.get("action") == "subscribe":
                    await websocket.send_json({"type": "subscribed", "channels": msg.get("channels", [])})
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "Invalid JSON"})
    except WebSocketDisconnect:
        await manager.disconnect(websocket)
    except Exception as e:
        logger.warning(f"WebSocket error: {e}")
        await manager.disconnect(websocket)

START_TIME = time.time()

@app.on_event("startup")
async def startup_event():
    asyncio.create_task(background_publisher())
    logger.info("OpenClaw Embedded Monitor started")

@app.on_event("shutdown")
async def shutdown_event():
    pool.close_all()
    logger.info("OpenClaw Embedded Monitor shutdown")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=18080, log_level="info")
