# -*- coding: utf-8 -*-
"""
股性规则引擎 — A股17条做T心法 → if-then 硬约束
读 rules.yaml → 对 context 执行裁决 → 出 verdict
独立模块, 不侵入现有代码
"""
import yaml
import os
from datetime import datetime
from typing import Dict, List, Any

RULES_FILE = os.path.join(os.path.dirname(__file__), 'rules.yaml')

def _load_rules() -> List[Dict]:
    with open(RULES_FILE, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)['rules']

def _check_trigger(rule: Dict, ctx: Dict) -> bool:
    """检查规则触发条件"""
    trigger = rule.get('trigger', {})
    if not trigger: return False
    
    for logic, conditions in trigger.items():
        if logic == 'all':
            if not all(_eval_cond(c, ctx) for c in conditions): return False
        elif logic == 'any':
            if not any(_eval_cond(c, ctx) for c in conditions): return False
    
    return True

def _eval_cond(cond: Dict, ctx: Dict) -> bool:
    field = cond.get('field', '')
    op = cond.get('op', 'eq')
    value = cond.get('value')
    
    actual = ctx.get(field)
    if actual is None:
        return False  # 缺数据=条件不满足
    
    if op == 'eq': return actual == value
    if op == 'neq': return actual != value
    if op == 'gt': return actual > value
    if op == 'gte': return actual >= value
    if op == 'lt': return actual < value
    if op == 'lte': return actual <= value
    return False

def evaluate(ctx: Dict, observe_only: bool = False) -> Dict:
    """
    主入口: 对做T决策上下文进行股性规则裁决
    
    Args:
        ctx: 决策上下文 (字段见 SPEC §1.2)
        observe_only: True=只记日志不裁决, False=正常裁决
    
    Returns:
        verdict: {final_action, priority_delta, flags, vetoed_by, confidence_mult, explain}
    """
    rules = _load_rules()
    
    verdict = {
        'final_action': 'allow',
        'priority_delta': 0,
        'flags': [],
        'vetoed_by': [],
        'risk_orders': [],
        'confidence_mult': 1.0,
        'explain': [],
        'observe_only': observe_only,
    }
    
    # 按priority排序, 高优先先执行
    active_rules = [r for r in rules if r.get('enabled', True)]
    active_rules.sort(key=lambda x: x.get('priority', 0), reverse=True)
    
    for rule in active_rules:
        # 检查数据依赖
        deps = rule.get('data_deps', [])
        missing = [d for d in deps if ctx.get(d) is None]
        
        if missing:
            on_missing = rule.get('on_missing', 'skip')
            if on_missing == 'downgrade':
                verdict['confidence_mult'] *= 0.85
                verdict['explain'].append({
                    'rule_id': rule['id'],
                    'heuristic': rule.get('heuristic', ''),
                    'data_seen': {k: ctx.get(k) for k in deps},
                    'action': f'downgrade: missing {missing}',
                })
            elif on_missing == 'skip':
                continue
        
        # 检查触发
        if not _check_trigger(rule, ctx):
            continue
        
        # 执行动作
        action = rule.get('action', {})
        action_type = action.get('type', 'flag')
        
        explain_entry = {
            'rule_id': rule['id'],
            'heuristic': rule.get('heuristic', ''),
            'data_seen': {k: ctx.get(k) for k in deps},
            'action': action.get('reason', action_type),
        }
        
        if action_type == 'veto':
            # scope 兼容写在 rule 顶层或 action 内
            scope = rule.get('scope') or action.get('scope', 'all')
            # 如果ctx指定了方向且scope是buy, 只在买入时否决
            if scope == 'buy' and ctx.get('direction', '') in ['sell_then_buy', 'hold']:
                # 卖出/止损永不被拦
                explain_entry['action'] = f'跳过(veto scope=buy, direction={ctx.get("direction")})'
                verdict['explain'].append(explain_entry)
                continue
            
            if not observe_only:
                verdict['final_action'] = 'veto'
            verdict['vetoed_by'].append(rule['id'])
            explain_entry['action'] = f'veto: {action.get("reason")}'
            
        elif action_type == 'priority_delta':
            if not observe_only:
                verdict['priority_delta'] += action.get('delta', 0)
            explain_entry['action'] = f'priority {action.get("delta",0):+d}: {action.get("reason")}'
            
        elif action_type == 'flag':
            label = action.get('flag_label', rule['id'])
            verdict['flags'].append({'rule': rule['id'], 'label': label, 'note': action.get('reason', '')})
            explain_entry['action'] = f'flag [{label}]: {action.get("reason")}'

        elif action_type == 'risk_order':
            # 风控指令(如 K15 时间止损): 减半/清仓, 不改方向只降仓位
            order = {
                'rule': rule['id'],
                'order_type': action.get('order_type', 'reduce'),  # reduce / clear
                'note': action.get('reason', ''),
            }
            verdict['risk_orders'].append(order)
            explain_entry['action'] = f"risk_order [{order['order_type']}]: {action.get('reason')}"

        verdict['explain'].append(explain_entry)
    
    # 有veto且非观察模式 → final_action=veto
    # observe模式只记录vetoed_by(用于观察"若enforce会否决谁"), 不改裁决=只标记不否决
    if verdict['vetoed_by'] and not observe_only:
        verdict['final_action'] = 'veto'

    return verdict


def format_verdict_card(verdict: Dict) -> str:
    """格式化裁决卡片(供推送用)"""
    lines = []
    lines.append(f"⚖️ 股性规则引擎 ({'观察模式' if verdict.get('observe_only') else '执行模式'})")
    lines.append(f"   裁决: {verdict['final_action']}")
    lines.append(f"   优先度调整: {verdict['priority_delta']:+d}")
    lines.append(f"   置信度乘子: {verdict['confidence_mult']:.2f}")
    
    if verdict['vetoed_by']:
        lines.append(f"   VETO规则: {', '.join(verdict['vetoed_by'])}")
    
    if verdict['flags']:
        lines.append(f"   标记: {', '.join(f['label'] for f in verdict['flags'])}")
    
    if verdict.get('explain'):
        lines.append(f"   解释链:")
        for e in verdict['explain'][-5:]:  # 最多5条
            lines.append(f"     {e['rule_id']} | {e['heuristic']}: {e['action']}")
    
    return '\n'.join(lines)


if __name__ == '__main__':
    # 单元测试
    print("=== 规则引擎测试 ===")
    
    # 测试1: 退潮否决
    ctx1 = {'sector_phase': 'decline', 'code': '000938.SZ', 'direction': 'buy_then_sell'}
    v = evaluate(ctx1)
    print(f"\n退潮板块买入: {v['final_action']} vetoed_by={v['vetoed_by']}")
    assert v['final_action'] == 'veto'
    
    # 测试2: 退潮但卖出不受限
    ctx2 = {'sector_phase': 'decline', 'code': '000938.SZ', 'direction': 'sell_then_buy'}
    v2 = evaluate(ctx2)
    print(f"退潮板块卖出: {v2['final_action']} vetoed_by={v2['vetoed_by']}")
    assert v2['final_action'] == 'allow'  # 卖出不否决
    
    # 测试3: 诱多
    ctx3 = {'l2_order_ratio': 1.5, 'l2_trans_ratio': 0.6, 'direction': 'buy_then_sell'}
    v3 = evaluate(ctx3)
    print(f"诱多信号: {v3['final_action']} vetoed_by={v3['vetoed_by']}")
    assert v3['final_action'] == 'veto'
    
    # 测试4: 正常情况加权(补全 index_change/market_state/resonance 避免无谓降级)
    ctx4 = {
        'code': '002896.SZ', 'change_pct': 2.5, 'amp_5d': 5.5, 'vol_ratio': 2.0,
        'mf_memory_score': 65, 'hour_minute': '14:35', 'day_of_week': 2,
        'index_change': 0.5, 'market_state': 'normal', 'resonance_count': 2,
        'sector_phase': 'uptrend', 'l2_order_ratio': 1.1, 'l2_trans_ratio': 1.2,
        'direction': 'buy_then_sell',
    }
    v4 = evaluate(ctx4)
    print(f"正常加权: action={v4['final_action']} delta={v4['priority_delta']:+d} conf={v4['confidence_mult']:.2f}")
    assert v4['final_action'] == 'allow'
    assert v4['priority_delta'] > 0
    assert v4['confidence_mult'] == 1.0  # 无缺失字段 → 不降级

    # 测试5: 死股
    ctx5 = {'code': '600010.SZ', 'vol_ratio': 0.2, 'amp_5d': 1.5}
    v5 = evaluate(ctx5)
    print(f"死股: action={v5['final_action']} delta={v5['priority_delta']:+d}")
    assert v5['priority_delta'] < 0

    # 测试6(BUG-4回归): observe模式命中veto → 只记录vetoed_by, final_action仍allow
    v6 = evaluate(ctx1, observe_only=True)
    print(f"observe退潮: action={v6['final_action']} vetoed_by={v6['vetoed_by']}")
    assert v6['final_action'] == 'allow' and v6['vetoed_by'] == ['R-K16']

    # 测试7(K12): 三维共振加分
    ctx7 = {'code': 'x', 'resonance_count': 3, 'amp_5d': 5, 'direction': 'buy_then_sell'}
    v7 = evaluate(ctx7)
    print(f"三维共振: delta={v7['priority_delta']:+d} flags={[f['label'] for f in v7['flags']]}")
    assert v7['priority_delta'] >= 3

    print("\nAll 7 tests passed")
