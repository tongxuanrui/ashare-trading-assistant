"""K2.6 子session重试工具 — 解决lightContext超时问题"""
import time

# 标准K2.6调用模板（不加lightContext，重试逻辑）
K26_CALL_TEMPLATE = {
    'mode': 'run',
    'model': 'moonshot/kimi-k2.6',
    'thinking': 'high',
    'runTimeoutSeconds': 90,
    # NO lightContext — 默认=False即有完整上下文
}

def build_k26_task(code: str, name: str, data: str) -> dict:
    """构建标准K2.6分析任务"""
    task = """分析%s(%s)做T机会。数据:%s

童心策略:超短做T、数据驱动、风险第一、板块优先、MA20核心。

输出: 方向(买/卖/观望) | 价位 | 仓位%% | 止损 | 理由 | 信心1-10
不查数据。需更多用REQUEST。""" % (name, code, data)
    
    return {**K26_CALL_TEMPLATE, 'task': task}

def build_k26_retry_task(code: str, name: str, data: str, prev_error: str) -> dict:
    """K2.6超时后的重试任务(更精简的prompt)"""
    task = """重试分析%s(%s)。上次超时:%s

数据:%s
仅输出:方向/价位/止损/信心1-10""" % (name, code, prev_error, data[:500])
    
    return {**K26_CALL_TEMPLATE, 'task': task, 'runTimeoutSeconds': 60}
