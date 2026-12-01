# -*- coding: utf-8 -*-
"""独立OpenClaw网关守护进程。

不依赖OpenClaw网关心跳。检查真实HTTP可用性；进程退出立即拉起，进程假活连续
失败后清理精确匹配的网关进程并重启。可由用户启动项或Windows服务托管。
"""
from __future__ import annotations

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
DEFAULT_CONFIG=ROOT/"config"/"gateway_guardian.json"
CREATE_NO_WINDOW=getattr(subprocess,"CREATE_NO_WINDOW",0)
CREATE_NEW_PROCESS_GROUP=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0)


def load_config(path=DEFAULT_CONFIG):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def setup_logger(path: str):
    target=Path(path); target.parent.mkdir(parents=True,exist_ok=True)
    logger=logging.getLogger("openclaw.gateway_guardian"); logger.setLevel(logging.INFO); logger.handlers.clear()
    handler=RotatingFileHandler(target,maxBytes=5*1024*1024,backupCount=5,encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s")); logger.addHandler(handler)
    return logger


def atomic_json(path: str,payload: dict):
    target=Path(path); target.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=target.name+".",suffix=".tmp",dir=target.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(payload,f,ensure_ascii=False,indent=2,default=str); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,target)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def load_incident(config: dict) -> dict:
    try:
        value=json.loads(Path(config["incident_file"]).read_text(encoding="utf-8-sig"))
        return value if isinstance(value,dict) else {"active":False}
    except (OSError,ValueError,TypeError,KeyError):
        return {"active":False}


def save_incident(config: dict,state: dict) -> None:
    atomic_json(config["incident_file"],state)


def notify_incident(config: dict,event: str,reason: str,started_at: str|None=None,
                    duration_seconds: int|None=None,old_pids=None,new_pids=None) -> bool:
    """通过Supervisor统一队列外发；网关下线时仍可发送。"""
    from core.notification_gateway import enqueue_text
    now=datetime.now().isoformat(timespec="seconds")
    if event=="down":
        title="🚨 OpenClaw网关故障"
        content=(f"检测时间：{now}\n原因：{reason}\n"
                 f"原网关PID：{','.join(map(str,old_pids or [])) or '无'}\n"
                 "守护器已开始自动拉起，请等待恢复通知。")
        event_type="gateway_down"; severity="critical"; key="gateway_guardian:down"
    else:
        title="✅ OpenClaw网关已恢复"
        content=(f"恢复时间：{now}\n故障开始：{started_at or '未知'}\n"
                 f"恢复耗时：{duration_seconds if duration_seconds is not None else '未知'}秒\n"
                 f"新网关PID：{','.join(map(str,new_pids or [])) or '未知'}\nHTTP和飞书数据通道已重新启动。")
        event_type="gateway_recovered"; severity="info"; key="gateway_guardian:recovered"
    queue_root=Path(config["notification_queue_root"]) if config.get("notification_queue_root") else None
    return enqueue_text(content,title=title,source="gateway_guardian",event_type=event_type,
                        severity=severity,dedup_key=key,cooldown_seconds=300,queue_root=queue_root)


def gateway_processes():
    import psutil
    found=[]
    for process in psutil.process_iter(["pid","name","cmdline","create_time"]):
        try:
            command=" ".join(process.info.get("cmdline") or [])
            low=command.lower().replace("\\","/")
            if "openclaw.mjs" in low and " gateway " in f" {low} " and "18789" in low:
                found.append(process)
        except (psutil.NoSuchProcess,psutil.AccessDenied):
            continue
    return found


def inherited_startup_grace(processes, now: float, grace_seconds: float) -> float:
    """Recover startup grace when the guardian restarts before the gateway is ready."""
    created=[]
    for process in processes:
        try:
            created.append(float(process.create_time()))
        except Exception:
            continue
    if not created:
        return 0.0
    deadline=min(created)+max(0.0,float(grace_seconds))
    return deadline if deadline>now else 0.0


def grace_after_health(healthy: bool, grace_until: float) -> float:
    """A successful HTTP probe ends startup mode permanently for this process run."""
    return 0.0 if healthy else grace_until


def tcp_ready(port: int,timeout: float=1.0) -> bool:
    try:
        with socket.create_connection(("127.0.0.1",int(port)),timeout=timeout): return True
    except OSError:
        return False


def http_health(config: dict) -> tuple[bool,str]:
    if not tcp_ready(int(config["port"]),min(1.0,float(config.get("request_timeout_seconds",5)))):
        return False,"tcp_not_listening"
    try:
        request=Request(config["health_url"],headers={"User-Agent":"OpenClaw-GatewayGuardian/1.0"})
        with urlopen(request,timeout=float(config.get("request_timeout_seconds",5))) as response:
            body=response.read(8192)
            if int(response.status)!=200: return False,f"http_{response.status}"
            if len(body)<100: return False,"http_body_too_small"
            return True,f"http_200_bytes_{len(body)}"
    except Exception as exc:
        return False,f"http_error:{type(exc).__name__}:{str(exc)[:120]}"


def stop_gateway(logger) -> list[int]:
    import psutil
    processes=gateway_processes(); stopped=[]
    # 先子后父，且只处理命令行精确匹配OpenClaw gateway的Node进程。
    processes.sort(key=lambda p:len(p.parents()),reverse=True)
    for process in processes:
        try: process.terminate(); stopped.append(process.pid)
        except (psutil.NoSuchProcess,psutil.AccessDenied): pass
    _,alive=psutil.wait_procs(processes,timeout=10)
    for process in alive:
        try: process.kill()
        except (psutil.NoSuchProcess,psutil.AccessDenied): pass
    logger.warning("stopped gateway pids=%s",stopped)
    return stopped


def gateway_environment(config: dict) -> dict:
    env=os.environ.copy(); home=str(Path(config["user_home"]))
    env.update({
        "USERPROFILE":home,"HOME":home,
        "APPDATA":str(Path(home)/"AppData"/"Roaming"),
        "LOCALAPPDATA":str(Path(home)/"AppData"/"Local"),
        "OPENCLAW_GATEWAY_PORT":str(config["port"]),
    })
    for key,value in config.get("gateway_environment",{}).items():
        if value is None:
            env.pop(str(key),None)
        else:
            env[str(key)]=str(value)
    return env


def start_gateway(config: dict,logger) -> int:
    node=Path(config["node_path"]); script=Path(config["openclaw_script"])
    if not node.is_file() or not script.is_file():
        raise FileNotFoundError(f"gateway runtime missing node={node} script={script}")
    out_path=Path(config["gateway_stdout"]); err_path=Path(config["gateway_stderr"])
    out_path.parent.mkdir(parents=True,exist_ok=True); err_path.parent.mkdir(parents=True,exist_ok=True)
    out=out_path.open("ab",buffering=0); err=err_path.open("ab",buffering=0)
    try:
        process=subprocess.Popen([str(node),str(script),"gateway","--port",str(config["port"])],
            cwd=config["working_directory"],env=gateway_environment(config),stdin=subprocess.DEVNULL,
            stdout=out,stderr=err,creationflags=CREATE_NO_WINDOW|CREATE_NEW_PROCESS_GROUP,close_fds=True)
    finally:
        out.close(); err.close()
    logger.warning("started gateway pid=%s",process.pid); return int(process.pid)


def acquire_lock(path: str):
    import psutil
    target=Path(path); target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():
        try:
            pid=int(target.read_text(encoding="ascii").strip())
            if psutil.pid_exists(pid):
                command=" ".join(psutil.Process(pid).cmdline()).lower().replace("\\","/")
                if "gateway_guardian.py" in command:
                    raise RuntimeError(f"gateway guardian already running pid={pid}")
        except (ValueError,psutil.NoSuchProcess,psutil.AccessDenied): pass
        target.unlink(missing_ok=True)
    fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY); os.write(fd,str(os.getpid()).encode("ascii")); return fd,target


def run(config: dict,once: bool=False) -> int:
    logger=setup_logger(config["log_file"]); fd,lock=acquire_lock(config["pid_file"])
    failures=0; restarts=0; last_restart=0.0; last_status=None; restart_times=[]
    initial_processes=gateway_processes()
    grace_until=inherited_startup_grace(
        initial_processes,time.time(),float(config.get("startup_grace_seconds",45)))
    incident=load_incident(config)
    try:
        logger.info("guardian started pid=%s once=%s inherited_grace_seconds=%s",os.getpid(),once,
                    max(0,int(grace_until-time.time())))
        while True:
            now=time.time(); processes=gateway_processes(); healthy,reason=http_health(config)
            restart_window=float(config.get("restart_window_seconds",1800))
            restart_limit=max(1,int(config.get("max_restarts_in_window",3)))
            restart_times=[stamp for stamp in restart_times if now-stamp<restart_window]
            restart_allowed=len(restart_times)<restart_limit
            action="none"
            if healthy:
                grace_until=grace_after_health(True,grace_until)
                failures=0; status="healthy"
            elif not processes:
                if restart_allowed and now-last_restart>=float(config.get("restart_cooldown_seconds",60)):
                    start_gateway(config,logger); restarts+=1; last_restart=now
                    restart_times.append(now)
                    grace_until=now+float(config.get("startup_grace_seconds",45)); action="start_missing"
                    status="recovering"
                elif not restart_allowed:
                    status="degraded"
                    reason=f"{reason};restart_circuit_open:{len(restart_times)}/{restart_limit}_in_{int(restart_window)}s"
                else:
                    status="recovering"
            elif now<grace_until:
                status="starting"
            else:
                failures+=1; status="unhealthy"
                if failures>=int(config.get("failure_threshold",3)) and restart_allowed and now-last_restart>=float(config.get("restart_cooldown_seconds",60)):
                    stopped=stop_gateway(logger); start_gateway(config,logger); restarts+=1; last_restart=now
                    restart_times.append(now)
                    grace_until=now+float(config.get("startup_grace_seconds",45)); failures=0
                    action=f"restart_unhealthy:{stopped}"; status="recovering"
                elif failures>=int(config.get("failure_threshold",3)) and not restart_allowed:
                    status="degraded"
                    reason=f"{reason};restart_circuit_open:{len(restart_times)}/{restart_limit}_in_{int(restart_window)}s"
            if action!="none" and not incident.get("active"):
                incident={"active":True,"started_at":datetime.now().isoformat(timespec="seconds"),
                          "reason":reason,"old_pids":[p.pid for p in processes],"down_notified":False}
                try:
                    incident["down_notified"]=notify_incident(config,"down",reason,old_pids=incident["old_pids"])
                except Exception as exc:
                    logger.error("gateway down notification enqueue failed: %s",exc)
                save_incident(config,incident)
            if healthy and incident.get("active"):
                started=incident.get("started_at"); duration=None
                try: duration=max(0,int((datetime.now()-datetime.fromisoformat(started)).total_seconds()))
                except (ValueError,TypeError): pass
                try:
                    incident["recovery_notified"]=notify_incident(config,"recovered",reason,
                        started_at=started,duration_seconds=duration,new_pids=[p.pid for p in processes])
                except Exception as exc:
                    logger.error("gateway recovery notification enqueue failed: %s",exc)
                incident.update({"active":False,"recovered_at":datetime.now().isoformat(timespec="seconds"),
                                 "duration_seconds":duration,"new_pids":[p.pid for p in processes]})
                save_incident(config,incident)
            payload={"status":status,"reason":reason,"action":action,"guardian_pid":os.getpid(),
                     "gateway_pids":[p.pid for p in processes],"consecutive_failures":failures,
                     "restart_count":restarts,"restart_window_count":len(restart_times),
                     "restart_window_limit":restart_limit,"incident_active":bool(incident.get("active")),
                     "updated_at":datetime.now().isoformat(timespec="seconds")}
            atomic_json(config["health_file"],payload)
            if status!=last_status or action!="none": logger.info("health=%s reason=%s action=%s",status,reason,action)
            last_status=status
            if once: return 0 if healthy else 2
            time.sleep(max(5,int(config.get("interval_seconds",15))))
    finally:
        try: os.close(fd)
        except OSError: pass
        lock.unlink(missing_ok=True)


def main():
    parser=argparse.ArgumentParser(); parser.add_argument("--config",default=str(DEFAULT_CONFIG)); parser.add_argument("--once",action="store_true")
    args=parser.parse_args(); config=load_config(args.config)
    if not config.get("enabled",True): return 0
    return run(config,args.once)


if __name__=="__main__": raise SystemExit(main())
