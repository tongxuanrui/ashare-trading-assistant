# -*- coding: utf-8 -*-
"""
新闻守护进程看门狗 — 每分钟检查daemon是否存活, 掉线自动拉起
作为独立pythonw进程跑, 开机自启
"""
import subprocess, time, sys
sys.path.insert(0, '.')

def start_nats():
    """拉起 NATS L2 服务。"""
    try:
        subprocess.Popen(
            ['pythonw', './services/level2/l2_nats_service.py'],
            cwd='.',
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        return True
    except:
        return False

def check_nats_health():
    """检测 NATS 是否活着：l2_trans 最近10分钟有写入。"""
    try:
        from core.l2_pg import fetchone
        from datetime import datetime
        now = datetime.now()
        # 行情服务器交易时段检查；盘前、午休和收盘后不判故障。
        if now.hour < 9 or now.hour >= 15:
            return 'skip'
        if now.hour == 9 and now.minute < 40:  # 开盘10分钟给它启动时间
            return 'skip'
        # 午休静默(11:30-13:00不检查)
        if now.hour == 11 and now.minute >= 30:
            return 'skip'
        if now.hour == 12:
            return 'skip'
        row = fetchone("""
            SELECT max(created_at) FROM l2_trans 
            WHERE created_at >= now()-INTERVAL '10 minutes'
        """)
        if row and row[0]:
            return 'ok'
        return 'dead'
    except:
        return 'unknown'

def kill_l2_process():
    """先杀旧MQTT进程, 防互踢"""
    try:
        # 兼容旧函数名，只处理NATS接收器窗口。
        subprocess.run(['taskkill', '/F', '/FI', 'WINDOWTITLE eq l2_nats*'],
                      capture_output=True, timeout=5)
    except:
        pass

def is_daemon_running():
    try:
        r = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq pythonw.exe'],
                          capture_output=True, text=True, timeout=5)
        lines = [l for l in r.stdout.split('\n') if 'pythonw' in l]
        return len(lines) >= 2  # 自身+daemon至少2个
    except:
        return True  # 不确定时不乱杀

def start_daemon():
    try:
        subprocess.Popen(
            ['pythonw', './core/news_daemon.py'],
            cwd='.',
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        return True
    except:
        return False

if __name__ == '__main__':
    print('Watchdog started')
    nats_alerted = False
    nats_last_restart = 0
    while True:
        # 1. Daemon检查
        if not is_daemon_running():
            print(f'Daemon lost, restarting...')
            start_daemon()
        
        # 2. NATS健康检查（每5分钟）
        from datetime import datetime
        now = datetime.now()
        if now.minute % 5 == 0:
            health = check_nats_health()
            if health == 'dead':
                # 冷却30分钟, 防止频繁重启导致互踢
                if time.time() - nats_last_restart > 1800:
                    print('NATS L2 断线(>10分钟无数据), 先杀旧进程再拉起...')
                    kill_l2_process()
                    time.sleep(3)  # 等旧进程完全退出
                    start_nats()
                    nats_last_restart = time.time()
                    if not nats_alerted:
                        try:
                            import sys; sys.path.insert(0, '.')
                            from core.feishu_bot import send_text_message
                            send_text_message('[L2] NATS断线超10分钟, 已自动重启')
                        except:
                            pass
                        nats_alerted = True
            elif health == 'ok':
                nats_alerted = False
        
        time.sleep(60)
