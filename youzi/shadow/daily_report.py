# -*- coding: utf-8 -*-
"""
盘后游资视角复盘报告 —— 把情绪+龙头+龙虎榜+接力期望+影子战绩拼成一条播报。

影子期默认只打印/返回文本，不推飞书（PUSH_ENABLED=false）。
推送复用现有飞书通道（集成点 _push），不改 core。
"""
import logging
from youzi.config import PUSH_ENABLED, SHADOW_MODE
from youzi.emotion import cycle_dashboard
from youzi.scanner import leader as leader_mod
from youzi.data import lhb_repo
from youzi.model import relay_premium
from youzi.shadow import paper_log

logger = logging.getLogger('youzi.shadow.report')


def build(date: str) -> str:
    """组装盘后复盘文本。"""
    emo = cycle_dashboard.compute(date, persist=True)
    parts = [cycle_dashboard.render(emo), ""]

    # 龙头卡位池（当日涨停重排）。compute(persist=True) 已把当日涨停落库，
    # 这里用 get_ups_by_date（不带 promoted 过滤），读缓存即可，省一次 API。
    from youzi.data import limit_up_repo
    today_ups = limit_up_repo.get_ups_by_date(date)
    if not today_ups:
        from youzi.data.sources import get_source
        today_ups = get_source().get_limit_up_list(date)
    by_theme = leader_mod.rank_by_theme(today_ups)
    leaders = leader_mod.leaders_only(by_theme)
    if leaders:
        parts.append("【题材龙头卡位】")
        for r in leaders[:6]:
            parts.append(f"  龙{r['leader_rank']} {r.get('name')}({r['code']}) "
                         f"{r.get('board_num')}板[{r.get('board_type','')}·{r.get('seal_quality','')}] "
                         f"题材[{r.get('theme','')}] 分{r['score']}")
        parts.append("")

    # 游资席位
    yz = lhb_repo.youzi_active(date)
    if yz:
        parts.append("【游资席位净买入】")
        for r in yz[:6]:
            parts.append(f"  {r.get('name')}({r['code']}) {r['seat_tag']} 净买{(r['net'] or 0)/1e8:.2f}亿")
        parts.append("")

    # 接力期望（对前几个龙头位置做统计）
    if leaders:
        parts.append("【接力期望（历史统计）】")
        seen = set()
        for r in leaders[:4]:
            key = r.get('board_num')
            if key in seen:
                continue
            seen.add(key)
            parts.append("  " + relay_premium.describe(board_num=key))
        parts.append("")

    # 影子战绩
    st = paper_log.stats()
    parts.append(f"【影子战绩】{st.get('note','')}")

    mode = "影子模式" if SHADOW_MODE else "实盘模式"
    parts.append(f"\n—— 游资视角复盘 · {mode} · 仅供研究，不构成操作建议 ——")
    return "\n".join(parts)


def _push(text: str) -> bool:
    """推飞书。落点可控（不和 L2 告警混群）：
    YOUZI_FEISHU_WEBHOOK 直填专用群 webhook → 优先；否则走 core.feishu_bot 的 YOUZI_FEISHU_GROUP。"""
    from youzi.config import FEISHU_WEBHOOK, FEISHU_GROUP
    try:
        if FEISHU_WEBHOOK:   # youzi 专用群，最干净
            import requests
            r = requests.post(FEISHU_WEBHOOK,
                              json={"msg_type": "text", "content": {"text": text}}, timeout=10)
            return r.status_code == 200
        from core.feishu_bot import send_text_message
        return send_text_message(text, group=FEISHU_GROUP)
    except Exception as e:
        logger.info(f"未推送（飞书不可用 / 未配置落点）：{e}")
        return False


def run(date: str, push: bool = None):
    """生成并(可选)推送盘后复盘。
    复盘是"研究报告"(已标注'仅供研究,不构成操作建议')，与影子模式正交：
    SHADOW_MODE 只管"不实盘/不发买卖信号"，研究报告按 PUSH_ENABLED 推飞书。
    push 显式传参可覆盖配置（agent 可按需控制）。"""
    text = build(date)
    print(text)
    do_push = PUSH_ENABLED if push is None else push
    if do_push:
        ok = _push(text)
        logger.info(f"飞书推送{'成功' if ok else '未发送'}")
    return text
