"""心法规则引擎 — 在K2.6输出后做后置否决/加权"""
import yaml, os
from typing import Dict, List

_RULES = None

def load_rules():
    global _RULES
    if _RULES is None:
        path = os.path.join(os.path.dirname(__file__), '..', 'rules', 'heuristics.yaml')
        with open(path, encoding='utf-8') as f:
            _RULES = yaml.safe_load(f)['rules']
    return _RULES

def check(context: Dict) -> List[Dict]:
    """检查所有规则,返回触发的规则列表"""
    rules = load_rules()
    hits = []
    for r in rules:
        try:
            if _eval_trigger(r['trigger'], context):
                hits.append({
                    'id': r['id'],
                    'name': r['name'],
                    'action': r['action'],
                    'reason': _safe_format(r.get('reason',''), context),
                    'source': r.get('source', ''),
                })
        except Exception as e:
            pass  # 规则评估失败,跳过
    return hits

def _safe_format(template, ctx):
    """安全格式化,缺变量用?替代"""
    import re
    for key in re.findall(r'\{(\w+)\}', template):
        val = ctx.get(key, '?')
        template = template.replace('{' + key + '}', str(val))
    return template

def _eval_trigger(trigger_str: str, ctx: Dict) -> bool:
    """安全评估触发条件"""
    # 允许的变量和操作符
    allowed = {
        'AND': ' and ', 'OR': ' or ', 'NOT': ' not ',
        '>=': '>=', '<=': '<=', '>': '>', '<': '<', '==': '==', '!=': '!=',
        'True': True, 'False': False, 'None': None,
    }
    # 解析并安全执行
    expr = trigger_str
    for k, v in allowed.items():
        if isinstance(v, str):
            expr = expr.replace(k, v)
    
    # 安全: 用eval但限制命名空间
    safe_ctx = {k: v for k, v in ctx.items() if isinstance(v, (int, float, bool, str))}
    try:
        return bool(eval(expr, {"__builtins__": {}}, safe_ctx))
    except:
        return False

def get_blocked_actions(hits: List[Dict]) -> List[str]:
    """提取被阻止的动作类型"""
    return [h['action'] for h in hits if h['action'].startswith('BLOCK')]

def get_warnings(hits: List[Dict]) -> List[Dict]:
    """提取警告"""
    return [h for h in hits if h['action'] in ('WARN', 'BOOST_PRIORITY')]

def summarize(hits: List[Dict]) -> str:
    """格式化规则命中摘要"""
    if not hits:
        return ''
    blocks = [h for h in hits if h['action'].startswith('BLOCK')]
    warns = [h for h in hits if h['action'] in ('WARN', 'BOOST_PRIORITY')]
    
    lines = []
    if blocks:
        lines.append('\n## ⛔ 心法否决\n')
        for h in blocks:
            lines.append(f"  [{h['id']}] {h['name']}: {h['reason']}")
    if warns:
        lines.append('\n## ⚠ 心法提醒\n')
        for h in warns:
            lines.append(f"  [{h['id']}] {h['name']}: {h['reason']}")
    return '\n'.join(lines)

# 测试
if __name__ == '__main__':
    # 模拟板块共振下跌场景
    ctx1 = {
        'sector_down_count': 4, 'stock_chg': -5.5,
        'sector_phase': '主升期', 'sector_score': 60,
        'sh_index_pct': 0.3, 'pool_down_ratio': 0.4,
        'hour': 14, 'minute': 35, 'five_dim': 30,
        'consecutive_losses': 0, 'price_up': False,
        'big_order_net': 0, 'l2_bs_ratio': 1.26,
        'vol_ratio': 1.3, 'data_integrity': 85,
        'position_pct': 25, 'prev_day_chg': 3.0,
        'sector_name': '算力', 'count': 4,
        'sh_pct': -1.5, 'down_ratio': 0.8,
    }
    hits = check(ctx1)
    print('5/21紫光场景:')
    print(summarize(hits))
    
    # 模拟天赐B/S偏卖
    ctx2 = dict(ctx1, **{
        'stock_chg': 0.6, 'l2_bs_ratio': 0.90, 'vol_ratio': 1.3,
        'sector_down_count': 0, 'five_dim': 72,
    })
    hits2 = check(ctx2)
    print('\n5/22天赐场景:')
    print(summarize(hits2))
