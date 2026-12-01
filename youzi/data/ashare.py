# -*- coding: utf-8 -*-
"""
A股习性工具 —— 板制识别 / 涨跌停幅度 / 情绪池过滤 / 封板质量。

为什么必须有它：A股不是一个均质市场，不同板块"涨停"的含义天差地别：
  主板(沪60x/深000x,002x,003x)   ±10%  —— 游资情绪主战场、连板梯队最干净
  创业板(300x/301x)              ±20%  —— 20cm，连板含义和10cm不同
  科创板(688x/689x)              ±20%  —— 机构为主，游资参与度低
  北交所(8xx/4xx/920x)           ±30%  —— 独立体系、流动性差，不入游资情绪
  ST/*ST                          ±5%   —— 保壳重组逻辑，规则完全不同
混在一起算"涨停家数/最高板/晋级率"=把苹果和橘子炖一锅 → 情绪温度失真。
"""

# 涨跌停幅度（百分比）
_LIMIT_PCT = {'主板': 10, '创业': 20, '科创': 20, '北交': 30, 'ST': 5}


def board_type(code: str, name: str = '') -> str:
    """按代码前缀 + 名称识别板制。"""
    if name and 'ST' in name.upper():
        return 'ST'
    c = str(code).zfill(6)
    p3, p2, p1 = c[:3], c[:2], c[:1]
    if p3 in ('688', '689'):
        return '科创'
    if p3 in ('300', '301'):
        return '创业'
    if p1 in ('8', '4') or p3 == '920':
        return '北交'
    return '主板'


def limit_pct(code: str, name: str = '') -> int:
    """该票的涨跌停幅度（%）。"""
    return _LIMIT_PCT.get(board_type(code, name), 10)


def is_emotion_pool(code: str, name: str = '', exclude_kechuang: bool = False) -> bool:
    """是否计入游资情绪/龙头池。
    默认剔除 ST(±5%规则不同) 和 北交(±30%独立体系)；
    exclude_kechuang=True 时连科创板一起剔除（更贴近传统游资主板+创业打法）。"""
    bt = board_type(code, name)
    if bt in ('ST', '北交'):
        return False
    if exclude_kechuang and bt == '科创':
        return False
    return True


def filter_pool(records: list, exclude_kechuang: bool = False) -> list:
    """过滤涨停列表，只留游资情绪池(主板/创业[/科创])。"""
    return [r for r in records
            if is_emotion_pool(r.get('code', ''), r.get('name', ''), exclude_kechuang)]


def seal_quality(r: dict) -> str:
    """封板质量（游资极看重）：封死板(一字/封死) > 换手板 > 烂板。
    open_times=开板次数；0=全天封死(最强但最难买)。"""
    opens = r.get('open_times') or 0
    if opens == 0:
        return '封死板'      # 含一字板，强但买不进，跟随系统要标注"难买"
    if opens <= 2:
        return '换手板'      # 开过又封回，可博弈
    return '烂板'            # 反复开板，弱，慎碰


def tag(r: dict) -> dict:
    """给一条涨停记录打上 A股习性标签（board/limit/封板质量），原地补字段。"""
    bt = board_type(r.get('code', ''), r.get('name', ''))
    r['board_type'] = bt
    r['limit_pct'] = _LIMIT_PCT.get(bt, 10)
    r['seal_quality'] = seal_quality(r)
    return r
