"""
服务看门狗 — 监控关键服务进程，挂掉自动重启并推送告警

在心跳中调用 check_services()，发现异常立即通知。
不需要 NSSM，纯 Python 实现。
"""

import subprocess
import logging
import os
from datetime import datetime, timedelta
from typing import Dict, List, Tuple

logger = logging.getLogger('services.watchdog')


def _check_tushare():
    from core.tushare_proxy import get_proxy
    return get_proxy().stock_basic(
        exchange='', list_status='L', fields='ts_code', limit=1
    )


def _check_clickhouse():
    from core.ch_query_gateway import QueryPolicy, create_readonly_client
    client = create_readonly_client(
        QueryPolicy(max_execution_time=10, max_result_rows=1)
    )
    try:
        return client.execute('SELECT 1')
    finally:
        client.disconnect()

# 关键服务定义
SERVICES = {
    'gateway_guardian': {
        'name': 'OpenClaw网关独立守护器',
        'script': 'services/gateway_guardian.py',
        'critical': True,
        'restart_on_failure': True,
        'health_file': 'logs/gateway_guardian_health.json',
        'health_stale_seconds': 60,
    },
    'ch_discovery': {
        'name': 'ClickHouse沪深主板盘后发现服务',
        'script': 'services/ch_discovery_service.py',
        'critical': False,
        'restart_on_failure': True,
        'health_file': 'data/ch_discovery/health.json',
        'health_stale_seconds': 180,
    },
    'l2_nats': {
        'name': 'L2 NATS 数据接收',
        'script': 'services/level2/l2_nats_service.py',
        'critical': True,
        'restart_on_failure': False,
        'alert_on_failure': True,
    },
    'news_analyzer': {
        'name': '新闻分析器',
        'script': 'services/news/news_analyzer_mq.py',
        'critical': False,
        'restart_on_failure': True,
    },
}

# 数据新鲜度检查
DATA_FRESHNESS = {
    'l2_flow': {
        'name': 'L2 逐笔数据',
        'max_age_hours': 24,
    },
    'news_records': {
        'name': '新闻采集',
        'max_age_hours': 3,
    },
}

# API 连通性检查
API_CHECKS = {
    'tushare': {
        'name': 'Tushare API',
        'test': _check_tushare,
    },
    'clickhouse': {
        'name': 'ClickHouse',
        'test': _check_clickhouse,
    },
    'bailian_search': {
        'name': '阿里百炼搜索',
        'test': lambda: __import__('requests').post('https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions', headers={'Authorization': f"Bearer {__import__('os').getenv('DASHSCOPE_API_KEY')}", 'Content-Type': 'application/json'}, json={'model': 'qwen-turbo', 'messages': [{'role': 'user', 'content': 'ping'}], 'max_tokens': 1}, timeout=10),
    },
    'deepseek_balance': {
        'name': 'DeepSeek API',
        'test': lambda: __import__('requests').get('https://api.deepseek.com/user/balance', headers={'Authorization': f"Bearer {__import__('os').getenv('DEEPSEEK_API_KEY')}"}, timeout=10),
    },
}


def get_python_processes() -> List[Dict]:
    """获取当前运行的 Python 进程列表"""
    try:
        import psutil
        processes=[]
        for proc in psutil.process_iter(['pid','name','cmdline']):
            name=(proc.info.get('name') or '').lower()
            if 'python' not in name: continue
            cmd=' '.join(proc.info.get('cmdline') or [])
            processes.append({'pid':str(proc.info['pid']),'cmd':cmd})
        return processes
    except Exception as e:
        logger.debug(f"psutil进程枚举失败，回退WMIC: {e}")
    try:
        result = subprocess.run(
            ['wmic', 'process', 'where', "name='python.exe'", 'get', 
             'ProcessId,CommandLine', '/format:csv'],
            capture_output=True, text=True, timeout=5
        )
        processes = []
        for line in result.stdout.strip().split('\n')[1:]:
            if not line.strip():
                continue
            parts = line.split(',')
            if len(parts) >= 3:
                pid = parts[1].strip()
                cmd = ','.join(parts[2:]).strip()
                processes.append({'pid': pid, 'cmd': cmd})
        return processes
    except Exception as e:
        logger.error(f"获取进程列表失败: {e}")
        return []


def is_service_running(script_name: str) -> bool:
    """检查服务是否在运行（支持NSSM服务+直接进程）"""
    # 方式1: 检查Python进程
    processes = get_python_processes()
    for p in processes:
        if script_name in p['cmd']:
            return True
    
    # 方式2: 检查Windows服务状态
    try:
        import subprocess
        svc_map = {
            'news_collector_service.py': 'OpenClaw-NewsCollector',
            'news_analyzer_mq.py': 'OpenClaw-NewsAnalyzer',
        }
        for pattern, svc_name in svc_map.items():
            if pattern in script_name:
                r = subprocess.run(['sc', 'query', svc_name], capture_output=True, text=True, timeout=5)
                if 'RUNNING' in r.stdout:
                    return True
    except:
        pass
    
    return False


def start_service(script_name: str) -> bool:
    """启动服务（后台运行）"""
    try:
        workspace = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        script_path = os.path.join(workspace, script_name)
        
        if not os.path.exists(script_path):
            logger.error(f"服务脚本不存在: {script_path}")
            return False
        
        subprocess.Popen(
            ['python', script_path],
            cwd=workspace,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        logger.info(f"已启动服务: {script_name}")
        return True
    except Exception as e:
        logger.error(f"启动服务失败 {script_name}: {e}")
        return False


def check_data_freshness() -> Dict:
    """检查关键数据的新鲜度"""
    from core.database import get_conn
    
    results = {}
    with get_conn() as conn:
        for table, config in DATA_FRESHNESS.items():
            try:
                if table == 'l2_flow':
                    from core.l2_pg import fetchone
                    row = fetchone("SELECT MAX(trade_date) FROM l2_flow")
                    last_date = row[0] if row else None
                elif table == 'news_records':
                    row = conn.execute(
                        "SELECT MAX(crawl_time) as last_time FROM news_records"
                    ).fetchone()
                    last_date = row['last_time'] if row else None
                else:
                    continue
                
                if last_date:
                    try:
                        if 'T' in str(last_date):
                            last_dt = datetime.fromisoformat(str(last_date).replace('Z', '+00:00'))
                        else:
                            last_dt = datetime.strptime(str(last_date), '%Y-%m-%d')
                    except:
                        last_dt = datetime.strptime(str(last_date)[:10], '%Y-%m-%d')
                    
                    age_hours = (datetime.now() - last_dt.replace(tzinfo=None)).total_seconds() / 3600
                    is_stale = age_hours > config['max_age_hours']
                    
                    results[table] = {
                        'name': config['name'],
                        'last_update': str(last_date)[:19],
                        'age_hours': round(age_hours, 1),
                        'is_stale': is_stale,
                        'status': 'stale' if is_stale else 'fresh',
                    }
            except Exception as e:
                results[table] = {
                    'name': config['name'],
                    'status': 'error',
                    'error': str(e),
                }
    
    return results


# 防重复告警：记录已告警的服务和时间
_alerted_services: Dict[str, datetime] = {}
_ALERT_COOLDOWN_MINUTES = 30

def _send_watchdog_alert(service_name: str):
    """服务异常时推送飞书告警（带冷却，避免刷屏）"""
    from core.notification_gateway import enqueue_payload

    now = datetime.now()
    last_alert = _alerted_services.get(service_name)
    if last_alert and (now - last_alert).total_seconds() < _ALERT_COOLDOWN_MINUTES * 60:
        return

    _alerted_services[service_name] = now
    msg = f"{service_name} 进程未运行\n时间: {now.strftime('%Y-%m-%d %H:%M:%S')}\n需要手动检查并重启"
    payload = {
        "msg_type": "post",
        "content": {
            "post": {
                "zh_cn": {
                    "title": f"🚨 服务异常: {service_name}",
                    "content": [[{"tag": "text", "text": msg}]]
                }
            }
        }
    }
    enqueue_payload(
        payload,
        source="service_watchdog",
        event_type="service_down",
        severity="critical",
        dedup_key=f"watchdog:{service_name}:down",
    )


def check_services() -> Dict:
    """
    综合服务健康检查 — 心跳中调用
    
    Returns:
        {
            'healthy': bool,
            'issues': [str],        # 问题列表（用于推送）
            'services': {...},      # 各服务状态
            'data_freshness': {...}, # 数据新鲜度
        }
    """
    issues = []
    service_status = {}
    need_restart = []
    
    # 1. 检查服务进程
    for svc_id, svc in SERVICES.items():
        running = is_service_running(svc['script'])
        health_issue = None
        health_file = svc.get('health_file')
        if running and health_file:
            try:
                import json
                hp = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), health_file)
                with open(hp, encoding='utf-8') as f:
                    health = json.load(f)
                stamp = health.get('heartbeat_at') or health.get('started_at')
                if not stamp:
                    health_issue = '健康文件缺少心跳时间'
                else:
                    age = (datetime.now() - datetime.fromisoformat(stamp).replace(tzinfo=None)).total_seconds()
                    if age > svc.get('health_stale_seconds', 90):
                        health_issue = f'业务心跳过期{age:.0f}秒'
                    elif health.get('status') == 'error':
                        health_issue = f"Worker错误: {health.get('error','unknown')[:80]}"
            except Exception as e:
                health_issue = f'健康检查失败: {str(e)[:80]}'
        service_status[svc_id] = {
            'name': svc['name'],
            'running': running,
            'critical': svc['critical'],
            'health_issue': health_issue,
        }

        if not running or health_issue:
            msg = f"{svc['name']} 进程未运行" if not running else f"{svc['name']} {health_issue}"
            issues.append(msg)
            if not running and svc.get('restart_on_failure'):
                need_restart.append(svc_id)
            elif svc.get('alert_on_failure'):
                _send_watchdog_alert(svc['name'])
    
    # 2. 自动重启
    restarted = []
    for svc_id in need_restart:
        if start_service(SERVICES[svc_id]['script']):
            restarted.append(SERVICES[svc_id]['name'])
    
    # 3. 检查数据新鲜度
    freshness = check_data_freshness()
    for table, info in freshness.items():
        if info.get('status') == 'stale':
            issues.append(
                f"{info['name']} 数据过期: 上次更新 {info['age_hours']}小时前"
            )
        elif info.get('status') == 'error':
            issues.append(f"{info['name']} 检查失败: {info.get('error')}")
    
    # 4. 检查 API 连通性（每4周期一次，节约资源）
    api_status = {}
    if datetime.now().minute % 4 == 0:  # 约每4次心跳检一次
        for api_id, cfg in API_CHECKS.items():
            try:
                result = cfg['test']()
                ok = result is not None and (not hasattr(result, 'status_code') or result.status_code == 200)
                api_status[api_id] = {'name': cfg['name'], 'ok': ok}
                if not ok:
                    issues.append(f"{cfg['name']} 连接异常")
            except Exception as e:
                api_status[api_id] = {'name': cfg['name'], 'ok': False, 'error': str(e)[:80]}
                issues.append(f"{cfg['name']} 不可用: {str(e)[:60]}")
    
    return {
        'healthy': len(issues) == 0,
        'issues': issues,
        'services': service_status,
        'data_freshness': freshness,
        'api_status': api_status,
        'restarted': restarted,
        'checked_at': datetime.now().isoformat(),
    }


def startup_health_check() -> Dict:
    """
    开盘前全链路健康检查 — 强制验证所有服务和API
    在盘前简报前调用，有异常立即推送
    """
    result = check_services()
    
    # 强制检查所有API（不受分钟限制）
    api_status = {}
    for api_id, cfg in API_CHECKS.items():
        try:
            test_result = cfg['test']()
            ok = test_result is not None and (
                not hasattr(test_result, 'status_code') or test_result.status_code == 200
            )
            api_status[api_id] = {'name': cfg['name'], 'ok': ok}
            if not ok:
                result['issues'].append(f"{cfg['name']} 连接异常")
        except Exception as e:
            api_status[api_id] = {'name': cfg['name'], 'ok': False, 'error': str(e)[:80]}
            result['issues'].append(f"{cfg['name']} 不可用")
    
    result['api_status'] = api_status
    result['healthy'] = len(result['issues']) == 0
    return result
