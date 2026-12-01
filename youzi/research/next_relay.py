# -*- coding: utf-8 -*-
"""
慢环（LLM）：盘后接力预判 —— 把决策从盘中(拼速度,你最弱)挪到盘后(拼研究,你最强)。

输入今日情绪+龙头+龙虎榜+溢价统计，让 LLM 选出"明日大概率被接力"的票+理由。
LLM 干它擅长的"讲题材逻辑、做归因"，不抢板。

集成点：_call_llm() 是接 core 现有模型客户端的唯一位置（read-only 调用，不改 core）。
当前留桩：构建好完整 prompt，模型调用降级返回 None，不影响骨架运行。
"""
import json
import logging

logger = logging.getLogger('youzi.research.next_relay')


def build_prompt(emotion: dict, leaders: list, youzi_lhb: list, premium_notes: list) -> str:
    """构建盘后接力预判 prompt（这部分是真的，接上模型即用）。"""
    lead_txt = "\n".join(
        f"  - {r.get('name')}({r['code']}) {r.get('board_num')}板 龙{r.get('leader_rank')} "
        f"封单{(r.get('seal_amount') or 0)/1e8:.2f}亿 题材[{r.get('theme','')}]"
        for r in leaders[:10]) or "  （无）"
    lhb_txt = "\n".join(
        f"  - {r.get('name')}({r['code']}) {r.get('seat_tag')} 净买{ (r.get('net') or 0)/1e8:.2f}亿"
        for r in youzi_lhb[:10]) or "  （无）"
    prem_txt = "\n".join(f"  - {p}" for p in premium_notes) or "  （样本不足）"

    return f"""你是资深游资交易员，只做盘后接力预判，不做盘中追板。

【今日情绪温度】
{emotion.get('stage')} —— {emotion.get('reasons')}
涨停{emotion.get('limit_up_count')}家 最高{emotion.get('max_height')}板 晋级率{emotion.get('promotion_rate')}

【今日各题材龙头（卡位池）】
{lead_txt}

【游资席位净买入（龙虎榜）】
{lhb_txt}

【历史接力溢价统计】
{prem_txt}

请基于以上，**只在情绪支持(启动/发酵/高潮)时**给出明日值得关注的接力候选：
1) 每只票：代码/名称、所属题材、接力逻辑、关键风险
2) 严格遵守纪律：退潮/冰点 → 直接回答"空仓"，不硬找票
3) 输出 JSON: {{"stage_ok": bool, "picks": [{{"code","name","theme","logic","risk"}}], "note"}}
只输出 JSON。"""


def _call_llm(prompt: str):
    """集成点（read-only）。

    ⚠️ 经 core 剖析后的重要结论：真正的 K2.6 跑在 OpenClaw 网关(agent本体)里，
       standalone 脚本调不到它；而 core/kimi_client.py 是半桩（平台URL是示例、
       _call_kimi_api 用的是老模型 moonshot-v1-8k）。所以**推荐架构**是：
       youzi 快环产出结构化盘面 → 由网关 agent 读 build_prompt() 的内容做接力推理，
       而不是这里自己调 LLM。下面 best-effort 试 kimi_chat，失败即优雅降级（返回 None，
       让 predict() 走"仅产出卡位池供人工/agent判断"分支）。
    """
    try:
        from core.kimi_client import kimi_chat
        r = kimi_chat(prompt)
        if isinstance(r, dict) and r.get('success'):
            return r.get('data')
        return None
    except Exception as e:
        logger.info(f"LLM 未接入/降级（预期：真K2.6在网关层）：{e}")
        return None


def predict(emotion: dict, leaders: list, youzi_lhb: list, premium_notes: list) -> dict:
    """盘后接力预判主流程。"""
    # 纪律前置：情绪不支持直接空仓，连 LLM 都不必调
    if emotion.get('stage') in ('退潮', '冰点'):
        return {'stage_ok': False, 'picks': [], 'note': f"情绪{emotion.get('stage')}→空仓，不预判"}

    prompt = build_prompt(emotion, leaders, youzi_lhb, premium_notes)
    raw = _call_llm(prompt)
    if not raw:
        return {'stage_ok': True, 'picks': [], 'note': 'LLM未接入(Phase2)，仅产出卡位池供人工判断',
                'prompt_ready': True}
    try:
        return json.loads(raw)
    except Exception:
        return {'stage_ok': True, 'picks': [], 'note': 'LLM返回非JSON', 'raw': raw[:500]}
