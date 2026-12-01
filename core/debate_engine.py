"""
多模型协作引擎 v3 — 适配童心超短做T风格

定位: 不是"辩论对错"，是"数据验证+策略合规"
- K2.6: 主动找机会，分析技术/资金/板块，给可操作建议
- DeepSeek: 验证数据完整、检查策略红线、确认风险可控
- 目标一致: 在有安全边际的前提下，找到可交易的做T机会
"""
import json, sys, os
from datetime import datetime
sys.path.insert(0, '.')

# ── 角色定位 (基于童心系统的操作风格) ──
ROLES = {
    'k26': {
        'name': 'K2.6·主分析师',
        'job': '基于技术/资金/板块三维数据，主动寻找做T机会',
        'style': '超短做T，今买明卖，追求高胜率小盈亏比',
        'model': 'moonshot/kimi-k2.6',
    },
    'ds': {
        'name': 'DeepSeek·数据风控',
        'job': '验证数据完整性、检查是否违反策略红线、确认止损在可接受范围',
        'style': '不判断方向，只判断数据是否支持K2.6的结论',
        'model': 'deepseek/deepseek-v4-pro',
    },
}

# ── 简洁高效prompt模板 ──

def k26_analysis_prompt(code: str, name: str, data: str) -> str:
    """K2.6主分析 — 极简prompt，避免超时"""
    return """分析%s(%s)做T机会。数据:%s
童心策略:超短做T/数据驱动/风险第一。给:方向/价位/仓位%%/止损/理由/信心1-10。不查数据。""" % (name, code, data)


def ds_verify_prompt(code: str, name: str, data: str, k26_verdict: str) -> str:
    """DeepSeek风控验证 — 极简"""
    return """验证K2.6对%s(%s)的分析。数据:%s。K2.6结论:%s
检查:数据完整性/策略合规/止损合理。输出:确认/有疑虑(具体指出)。""" % (name, code, data, k26_verdict)


# ── 飞书推送卡 ──
def build_result_card(verdict: dict) -> dict:
    return {
        'msg_type': 'interactive',
        'card': {
            'header': {
                'title': {'tag': 'plain_text', 'content': f'📊 {verdict.get("name","")}: {verdict.get("direction","")}'},
                'template': 'blue'
            },
            'elements': [
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': f'**{verdict.get("direction","")}** | 信心:{verdict.get("confidence","")}/10'}},
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': f'价位:{verdict.get("price","")} | 仓位:{verdict.get("position","")}% | 止损:{verdict.get("stop","")}'}},
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': f'理由: {verdict.get("reasons","")}'}},
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': f'风控: {verdict.get("risk_note","")}'}},
                {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': 'K2.6分析 + DeepSeek验证'}]}
            ]
        }
    }


def build_uncertainty_alert(reason: str, detail: str = '') -> dict:
    """不确定告警卡，立即推群"""
    return {
        'msg_type': 'interactive',
        'card': {
            'header': {
                'title': {'tag': 'plain_text', 'content': '⚠️ 系统不确定告警'},
                'template': 'red'
            },
            'elements': [
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': f'**原因:** {reason}'}},
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': f'**详情:** {detail}' if detail else ''}},
                {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': 'SOUL#32: 不确定立即推送'}]}
            ]
        }
    }


if __name__ == '__main__':
    print("Collaboration Engine v3 Ready")
    print(f"Roles: K2.6(主分析) + DeepSeek(风控验证)")
    print(f"Style: 超短做T，不辨方向只验证数据")
    print(f"Alert: 任何方信心<7或数据矛盾→立即推群webhook")
