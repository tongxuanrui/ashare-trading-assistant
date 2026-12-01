# -*- coding: utf-8 -*-
"""youzi 子系统配置 —— 独立于 core/config_center，不污染主配置。"""
import os

# ── 极简 .env 加载（workspace/.env），只 setdefault 不覆盖已有环境变量 ──
def _load_env():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env')
    if os.path.exists(p):
        for line in open(p, encoding='utf-8', errors='ignore'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.split('#')[0].strip())
_load_env()

# ── 路径 ──
YOUZI_DB_PATH = os.getenv('YOUZI_DB_PATH', './data/youzi.db')
MAIN_DB_PATH  = os.getenv('OPENCLAW_DB_PATH', './data/openclaw.db')  # 只读
TUSHARE_TOKEN = os.getenv('TUSHARE_TOKEN', '')
DATA_SOURCE   = os.getenv('YOUZI_DATA_SOURCE', 'tushare')   # tushare / sample

# ── 安全开关：影子模式默认开，绝不实盘；推送默认关，影子期不推交易信号 ──
SHADOW_MODE  = os.getenv('YOUZI_SHADOW', 'true').lower() == 'true'
PUSH_ENABLED = os.getenv('YOUZI_PUSH', 'false').lower() == 'true'

# ── 飞书落点（让 youzi 研究消息和 L2 告警分开，不混群）──
# 优先级：YOUZI_FEISHU_WEBHOOK(直填专用群webhook) > YOUZI_FEISHU_GROUP(走 feishu_groups 表) > default
FEISHU_WEBHOOK = os.getenv('YOUZI_FEISHU_WEBHOOK', '')   # 填了就发这个专用群
FEISHU_GROUP   = os.getenv('YOUZI_FEISHU_GROUP', 'default')

# ── A股情绪池过滤（习性核心）──
# 默认剔除 ST(±5%) 和 北交(±30%)；exclude_kechuang=True 连科创(±20%,机构为主)一起剔
POOL = {
    'exclude_kechuang': os.getenv('YOUZI_EXCLUDE_KECHUANG', 'false').lower() == 'true',
}

# ── 情绪周期阈值（白盒，可调）──
EMOTION = {
    'high_board_threshold': 4,   # >=4 板算高度板
    'promotion_strong': 0.45,    # 晋级率 >=45% 视为强
    'promotion_weak':   0.25,    # 晋级率 <=25% 视为弱（退潮信号）
    'break_rate_high':  0.30,    # 炸板率 >=30% 警惕
    'money_effect_pos': 0.0,     # 赚钱效应 >0 为正
    'ice_limit_up_max': 20,      # 涨停家数 <20 偏冰点
}

# ── 纪律红线（沿用主系统风控数值）──
DISCIPLINE = {
    'avoid_stages': ['退潮', '冰点'],  # 这些阶段一律空仓/回避
    'max_board_follow': 3,            # 只跟 <=3 板，高度板绝不接最后一棒
    'position_max_single': 0.30,
    'position_max_total': 0.80,
    'stop_loss_default': 0.05,
}

# ── 龙头卡位 ──
LEADER = {'min_seal_amount': 1e7}   # 封单 <1000万 的龙头降级

# ── 已知游资席位标签（用于给龙虎榜席位打标记，可持续补充）──
YOUZI_SEAT_TAGS = {
    '华鑫证券股份有限公司上海分公司': '赵老哥系',
    '中国银河证券股份有限公司绍兴': '章盟主系',
    '东方财富证券股份有限公司拉萨': '东财系/游资',
    '机构专用': '机构',
    '深股通专用': '北向', '沪股通专用': '北向',
}

def seat_tag(seat_name: str) -> str:
    """按关键词给席位打游资标签。"""
    for kw, tag in YOUZI_SEAT_TAGS.items():
        if kw in (seat_name or ''):
            return tag
    return '其他'
