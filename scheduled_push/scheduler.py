"""
轻量调度器 — 每个任务一个线程，threading.Event.wait 做可中断睡眠
"""
import threading
import logging
import importlib
from datetime import datetime, date

from .config import TASKS
from .time_utils import is_in_window, is_trade_day_cached

logger = logging.getLogger("scheduled_push.scheduler")


class TaskRunner:
    def __init__(self):
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._daily_done: dict[str, date] = {}

    def start(self):
        for cfg in TASKS:
            t = threading.Thread(
                target=self._loop,
                args=(cfg,),
                daemon=True,
                name=f"sp-{cfg['name']}",
            )
            t.start()
            self._threads.append(t)
        logger.info(f"已启动 {len(TASKS)} 个任务线程")

    def stop(self):
        self._stop.set()
        for t in self._threads:
            t.join(timeout=5)
        logger.info("所有任务已停止")

    def _loop(self, cfg: dict):
        name = cfg["name"]
        interval = cfg["interval"]
        handler = self._resolve(cfg["handler"])
        if handler is None:
            logger.error(f"[{name}] handler 解析失败，线程退出")
            return

        while not self._stop.is_set():
            try:
                if self._should_run(cfg):
                    logger.info(f"[{name}] 执行中...")
                    result = handler()
                    if cfg.get("once_daily"):
                        self._daily_done[name] = date.today()
                    logger.info(f"[{name}] 完成: {str(result)[:200]}")
            except Exception as e:
                logger.error(f"[{name}] 异常: {e}", exc_info=True)

            self._stop.wait(timeout=interval)

    def _should_run(self, cfg: dict) -> bool:
        if cfg.get("trade_day_only") and not is_trade_day_cached():
            return False
        if not is_in_window(cfg["window"]):
            return False
        if cfg.get("once_daily") and self._daily_done.get(cfg["name"]) == date.today():
            return False
        return True

    @staticmethod
    def _resolve(handler_path: str):
        try:
            module_path, func_name = handler_path.rsplit(".", 1)
            module = importlib.import_module(module_path)
            return getattr(module, func_name)
        except Exception as e:
            logger.error(f"解析 handler 失败 [{handler_path}]: {e}")
            return None
