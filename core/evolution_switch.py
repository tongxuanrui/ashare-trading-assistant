# -*- coding: utf-8 -*-
"""
系统进化开关 - 控制新模块是否生效
确保: 默认off, 不影响现有链路
"""
from core.business_config import get as get_business_config
from core.business_config import set as set_business_config

DEFAULTS = {
    'heuristic_engine.enabled': False,     # 股性规则引擎 (observe模式)
    't_orchestrator.enabled': False,        # 做T决策中枢
    'heuristic_engine.observe_only': True,  # True=只记日志不否决
}

def get_config(key: str):
    """读配置, 优先DB, 回退默认"""
    return get_business_config(key, DEFAULTS.get(key))

def set_config(key: str, value):
    """写配置"""
    set_business_config(key, value)

def is_heuristic_enabled() -> bool:
    return get_config('heuristic_engine.enabled') is True

def is_orchestrator_enabled() -> bool:
    return get_config('t_orchestrator.enabled') is True

def status() -> str:
    he = 'ON' if is_heuristic_enabled() else 'OFF'
    orc = 'ON' if is_orchestrator_enabled() else 'OFF'
    tm = 'ON' if get_config('timing_engine.enabled') else 'OFF'
    obs = 'observe' if get_config('heuristic_engine.observe_only') else 'enforce'
    return f"heuristic: {he}({obs}) | timing: {tm} | orchestrator: {orc}"
