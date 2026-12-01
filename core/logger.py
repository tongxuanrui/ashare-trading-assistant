"""
统一日志系统 — 替代所有 print() 和散落 logging.getLogger()
所有模块统一调用: from core.logger import log
"""
import logging, os, sys
from datetime import datetime
from pathlib import Path

LOG_DIR = Path('./logs')
LOG_DIR.mkdir(parents=True, exist_ok=True)

# 主日志文件(按天轮转)
LOG_FILE = LOG_DIR / f"tongxin_{datetime.now().strftime('%Y%m%d')}.log"

# 配置根日志
_root_logger = logging.getLogger('tongxin')
_root_logger.setLevel(logging.DEBUG)

# 避免重复添加handler
if not _root_logger.handlers:
    # 文件handler(详细)
    fh = logging.FileHandler(str(LOG_FILE), encoding='utf-8')
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        '%(asctime)s [%(levelname)-5s] %(name)s: %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    ))
    _root_logger.addHandler(fh)
    
    # 控制台handler(仅ERROR以上)
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.WARNING)
    ch.setFormatter(logging.Formatter('[%(levelname)s] %(name)s: %(message)s'))
    _root_logger.addHandler(ch)


def get_logger(name: str = None) -> logging.Logger:
    """获取统一日志器 — 替代 logging.getLogger(__name__)"""
    if name is None:
        import inspect
        frame = inspect.currentframe().f_back
        name = frame.f_globals.get('__name__', 'tongxin')
    return _root_logger.getChild(name)

# 便捷别名
log = get_logger('tongxin')


def log_event(module: str, event: str, detail: str = '', level: str = 'info'):
    """记录关键事件(结构化)"""
    msg = f"[{module}] {event}"
    if detail:
        msg += f" | {detail}"
    getattr(_root_logger, level)(msg)

# ===== 常用场景快捷函数 =====

def log_k26_call(code: str, direction: str, took_ms: float):
    """K2.6调用记录"""
    log_event('k26', f'分析{code} {direction}', f'{took_ms:.0f}ms')

def log_l2_query(code: str, took_ms: float):
    """L2查询耗时记录"""
    if took_ms > 500:
        log_event('l2', f'{code}查询慢', f'{took_ms:.0f}ms', 'warning')

def log_api_error(api: str, error: str):
    """API错误记录"""
    log_event('api', f'{api}错误', error, 'error')

def log_trade(code: str, action: str, price: float, qty: int, reason: str = ''):
    """交易记录"""
    log_event('trade', f'{action} {code} {qty}股@{price}', reason)

def log_heartbeat(task: str, status: str):
    """心跳任务记录"""
    if status not in ('skip', 'ok'):
        log_event('heartbeat', task, status, 'warning')

# ===== 使用示例 =====
if __name__ == '__main__':
    log.info('统一日志系统启动')
    log_event('test', '测试事件', 'extra detail')
    log_k26_call('603019', 'buy', 12000)
    log_l2_query('603019', 600)
    log.info('测试完成')
    print(f'日志文件: {LOG_FILE}')
