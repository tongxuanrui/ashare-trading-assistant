"""
K2.6 A2A 协议 — 生产级实现

DeepSeek(数据层) ←→ K2.6(分析层) 双向通信

协议规范:
- REQUEST:{数据项} → K2.6请求数据, DeepSeek必须秒回
- DATA:{数据包}   → DeepSeek推送数据
- ANALYZE:{结论}   → K2.6输出分析(带【分析完成】标记)
- ABORT:{原因}     → 熔断/超时/数据不足
"""
import json, time, re
from typing import Dict, List, Tuple

AGENT_CARD = """
[系统指令] 你是K2.6, A股超短做T分析师。
协议版本: A2A v1.0 | 角色: 分析层 | 搭档: DeepSeek(数据层)

规则:
1. 只看给的数据,不做外部假设
2. 需要更多数据 → 回复 "REQUEST:数据描述"
3. 分析完成 → 回复以 "【分析完成】" 结尾
4. 数据不足以给操作建议 → 回复 "ABORT:原因" + 只呈现已有数据
5. 不要搜索/执行代码/访问外部资源
"""

def pack_a2a_message(msg_type: str, content: str, round_num: int = 0, 
                     context: str = '') -> str:
    """打包A2A消息给K2.6"""
    header = AGENT_CARD
    if context:
        header += f"\n\n[会话上下文]\n{context}"
    header += f"\n\n[第{round_num}轮] {msg_type}: {content}"
    return header

def parse_a2a_response(response: str) -> Dict:
    """解析K2.6的A2A响应"""
    result = {
        'type': 'ANALYZE',
        'content': response,
        'requests': [],
        'done': False,
        'abort': False,
    }
    
    # 检测REQUEST
    reqs = re.findall(r'REQUEST[:\s]*([^\n\]]+)', response, re.IGNORECASE)
    if reqs:
        result['type'] = 'REQUEST'
        result['requests'] = [r.strip() for r in reqs]
    
    # 检测分析完成
    if '【分析完成】' in response:
        result['done'] = True
    
    # 检测熔断
    if 'ABORT' in response.upper():
        result['type'] = 'ABORT'
        result['abort'] = True
    
    # 提取操作建议
    m = re.search(r'买入[^\n]{0,20}|卖出[^\n]{0,20}|持仓[^\n]{0,20}|空仓[^\n]{0,20}', response)
    if m: result['action'] = m.group(0)
    
    return result

def estimate_rounds(stock_count: int) -> int:
    """根据股票数估算需要几轮"""
    if stock_count <= 1: return 2  # 单股分析: 深度+确认
    if stock_count <= 5: return 2  # 精选+定夺
    if stock_count <= 10: return 3 # 粗筛+精选+定夺
    return 4  # 粗筛+精选+定夺+确认

def build_round_context(history: List[Dict]) -> str:
    """从历史记录构建上下文"""
    ctx = []
    for i, h in enumerate(history):
        ctx.append(f"[第{i+1}轮] K2.6: {h.get('summary','')[:200]}")
    return '\n'.join(ctx) if ctx else ''

# ═══════════════ 测试 ═══════════════
if __name__ == '__main__':
    # 模拟完整A2A流程
    print('=== K2.6 A2A协议 测试 ===')
    print('Agent Card:', AGENT_CARD[:100], '...')
    
    # 模拟K2.6响应
    responses = [
        'TOP2: 天赐材料(82分) > 英维克(75分) REQUEST: 需要天赐MACD/布林/情绪因子',
        'MACD金叉确认,情绪中性偏多。建议58.00入场,半仓,止损57.20,止盈59.50。【分析完成】',
    ]
    
    history = []
    for i, resp in enumerate(responses, 1):
        result = parse_a2a_response(resp)
        result['round'] = i
        result['summary'] = resp[:100]
        history.append(result)
        print(f'\n第{i}轮:', result['type'], 
              '| REQUESTs:', result['requests'] if result['requests'] else '无',
              '| 完成:', result['done'],
              '| 熔断:', result['abort'])
    
    print('\n=== 会话总结 ===')
    print('轮次:', len(history))
    print('状态:', '分析完成' if history[-1]['done'] else '进行中')
    print('耗时估算:', sum([30,120,120,60][:len(history)]), '秒')
