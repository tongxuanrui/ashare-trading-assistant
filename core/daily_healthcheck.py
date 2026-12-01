# -*- coding: utf-8 -*-
# 每日系统全面体检 - 网关启动自动运行
import sqlite3, os, psutil, subprocess, sys, requests
from datetime import datetime
from core.config_center import WEBHOOK
from core.notification_gateway import enqueue_webhook, is_dispatcher_healthy
from core.l2_pg import fetchone

sys.path.insert(0, '.')

def ck(label, ok, detail=''):
    return ('[OK] ' + label) if ok else ('[FAIL] ' + label + ': ' + detail)

def run():
    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    issues, ok_cnt, fail_cnt, lines = [], 0, 0, []
    
    def add(label, ok, detail=''):
        nonlocal ok_cnt, fail_cnt
        if ok: ok_cnt += 1
        else: fail_cnt += 1; issues.append(label + ': ' + detail)
        lines.append(ck(label, ok, detail))
    
    # 1
    lines.append('**1. 核心服务**')
    nats_running = any(
        'l2_nats_service.py' in ' '.join(proc.info.get('cmdline') or [])
        for proc in psutil.process_iter(['cmdline'])
    )
    add('L2 NATS', nats_running)
    for svc, desc in [('OpenClaw-NewsCollector','新闻采集'),('OpenClaw-NewsAnalyzer','新闻分析')]:
        r = subprocess.run(['sc','query',svc], capture_output=True, text=True)
        add(desc, 'RUNNING' in r.stdout)
    
    # 2
    lines.append('**2. 数据库**')
    from core.database import DB_PATH
    db = str(DB_PATH)
    size = os.path.getsize(db) / 1e9
    c = sqlite3.connect('file:' + db + '?mode=ro', uri=True)
    cur = c.cursor()
    l2o = fetchone("SELECT MAX(trade_date) FROM l2_order")[0]
    l2f = fetchone("SELECT MAX(trade_date) FROM l2_flow")[0]
    hcnt = fetchone(
        "SELECT COUNT(*) FROM holdings "
        "WHERE owner='default' AND total_after<>0"
    )[0]
    c.close()
    
    lines.append('  大小: %.1fGB | L2最新: %s | 持仓: %d只' % (size, l2o, hcnt))
    add('L2同步', str(l2f) == str(l2o), 'flow=%s order=%s' % (l2f, l2o))
    add('DB大小', size < 25, '%.1fGB超限' % size)
    
    # 3
    lines.append('**3. 系统资源**')
    for d in ['D:', 'E:']:
        u = psutil.disk_usage(d)
        add(d + '盘', u.percent < 85, '已用%d%%' % u.percent)
        lines.append('  剩余: %.0fGB / %.0fGB' % (u.free/1e9, u.total/1e9))
    mem = psutil.virtual_memory()
    lines.append('  内存: %.1f/%.1fGB (%d%%)' % (mem.used/1e9, mem.total/1e9, mem.percent))
    add('内存', mem.percent < 90, '占用%d%%' % mem.percent)
    
    # 4
    lines.append('**4. 核心模块**')
    ws = '.'
    mods = ['core/k26_engine.py','core/breakout_scanner.py','core/archive_weekly.py',
            'core/trading_calendar.py','core/debate_engine.py','core/sandbox.py',
            'skills/paddle-ocr/config/.env','core/daily_healthcheck.py']
    for m in mods:
        add(m.split('/')[-1], os.path.exists(os.path.join(ws, m)))
    
    # 5
    lines.append('**5. 推送通道**')
    dispatcher_ok = is_dispatcher_healthy()
    add('统一通知出口', dispatcher_ok, '' if dispatcher_ok else 'Supervisor dispatcher未刷新')
    
    # 6
    lines.append('**6. 外部API**')
    # GitHub
    try:
        r = requests.get('https://api.github.com', timeout=5)
        add('GitHub API', r.status_code == 200, 'HTTP %d' % r.status_code)
    except:
        add('GitHub API', False, '连接失败')
    # Bailian
    try:
        api_key = os.getenv('DASHSCOPE_API_KEY')
        add('百炼(Key)', bool(api_key), '未配置' if not api_key else '')
    except:
        add('百炼(Key)', False, '检查失败')
    # OpenClaw exec
    try:
        r = subprocess.run(['python','-c','print(1)'], capture_output=True, timeout=5)
        add('OpenClaw exec', r.returncode == 0)
    except:
        add('OpenClaw exec', False, '执行失败')
    
    # 7
    lines.append('**7. 沙盒系统**')
    try:
        from core.sandbox import get_sandbox_stats
        s = get_sandbox_stats()
        lines.append('  模拟交易: %d笔 | 辩论: %d次 | 一致率: %.0f%%' % (s['total_trades'], s['debate_total'], s['agree_rate']))
        ok_cnt += 1
    except:
        fail_cnt += 1; issues.append('沙盒: 加载失败')
        lines.append(ck('沙盒', False, '加载失败'))
    
    # Grade
    total = ok_cnt + fail_cnt
    grade = 'A' if fail_cnt == 0 else ('B' if fail_cnt <= 3 else 'C')
    color = 'green' if fail_cnt == 0 else ('yellow' if fail_cnt <= 3 else 'red')
    
    issue_str = '无异常' if not issues else '; '.join(issues)
    
    card = {
        'msg_type': 'interactive',
        'card': {
            'header': {
                'title': {'tag': 'plain_text', 'content': '🩺 系统全面体检 [%s级] %s' % (grade, now)},
                'template': color
            },
            'elements': [
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': '\n'.join(lines)}},
                {'tag': 'hr'},
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': '**待修复:** ' + issue_str}},
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': '通过率: %d/%d' % (ok_cnt, total)}},
                {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': '网关启动自动体检 | 每天一次'}]}
            ]
        }
    }
    return enqueue_webhook(WEBHOOK, json=card, source=__name__).status_code == 200

if __name__ == '__main__':
    print('OK' if run() else 'FAIL')
