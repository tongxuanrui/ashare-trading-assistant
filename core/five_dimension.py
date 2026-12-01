#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
五维评分系统 — 100分制统一版

改造记录 2026-05-22:
- 将16分制升级为100分制，与 scripts/factors/ 的100分制体系统一
- 权重设计：技术30 + 资金25 + 板块20 + 大盘15 + 情绪10 = 100分
- 评分粒度更细，便于区分股票质量差异
- 保留原有接口兼容
"""

import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)


def calculate_five_dimension_score(
    price: float = 0,
    ma5: float = 0,
    ma10: float = 0,
    ma20: float = 0,
    ma60: float = 0,
    net_mf: float = 0,
    net_mf_5d: float = 0,
    turnover: float = 0,
    sector_change: float = 0,
    market_avg_change: float = 0,
    up_count: int = 0,
    down_count: int = 0,
    rsi: Optional[float] = None,
    macd_signal: str = 'neutral',
    vol_ratio: float = 1.0,
) -> Dict:
    """
    计算五维综合评分（100分制）

    Args:
        price: 当前价格
        ma5/ma10/ma20/ma60: 均线
        net_mf: 当日主力净流入（万元）
        net_mf_5d: 近5日主力净流入（万元）
        turnover: 换手率（%）
        sector_change: 板块涨跌幅（%）
        market_avg_change: 三大指数平均涨跌幅（%）
        up_count/down_count: 涨停/跌停家数
        rsi: RSI指标值（可选）
        macd_signal: MACD信号 'golden_cross'/'death_cross'/'divergence'/'neutral'
        vol_ratio: 量比

    Returns:
        dict: 各维度得分和总分
    """
    result = {
        'technical': 0,
        'fund': 0,
        'sector': 0,
        'market': 0,
        'sentiment': 0,
        'total': 0,
        'suggestion': '',
        'details': {}
    }

    # ═══════════════════════════════════════════════════════
    # 1. 技术形态评分（满分30分）
    # ═══════════════════════════════════════════════════════
    tech_score = 0
    tech_details = []

    # 均线多头排列（满分10分）
    if ma5 > ma10 > ma20 > ma60 and ma60 > 0:
        tech_score += 10
        tech_details.append("均线完美多头(+10)")
    elif ma5 > ma10 > ma20:
        tech_score += 7
        tech_details.append("短期多头MA5>MA10>MA20(+7)")
    elif ma5 > ma10:
        tech_score += 3
        tech_details.append("初步反弹MA5>MA10(+3)")
    else:
        tech_details.append("均线空头排列(0)")

    # 站上MA20（满分6分）
    if ma20 > 0:
        ma20_deviation = (price - ma20) / ma20 * 100
        if price > ma20:
            if ma20_deviation > 10:
                tech_score += 0  # 偏离过大不加分(超买风险)
                tech_details.append(f"偏离MA20 {ma20_deviation:.1f}%，超买不加分")
            elif ma20_deviation > 5:
                tech_score += 4
                tech_details.append(f"站上MA20 {ma20_deviation:.1f}%(+4)")
            else:
                tech_score += 6
                tech_details.append(f"站上MA20贴线(+6)")
        else:
            if ma20_deviation < -10:
                tech_score += 0
                tech_details.append(f"大幅跌破MA20({ma20_deviation:.1f}%)(+0)")
            else:
                tech_score += 2
                tech_details.append(f"接近MA20({ma20_deviation:.1f}%)(+2)")

    # RSI评分（满分5分）
    if rsi is not None:
        if 40 <= rsi <= 65:
            tech_score += 5
            tech_details.append(f"RSI {rsi:.1f} 健康区间(+5)")
        elif 30 <= rsi < 40:
            tech_score += 4
            tech_details.append(f"RSI {rsi:.1f} 偏低(+4)")
        elif 65 < rsi <= 75:
            tech_score += 3
            tech_details.append(f"RSI {rsi:.1f} 偏高(+3)")
        elif rsi < 30:
            tech_score += 2
            tech_details.append(f"RSI {rsi:.1f} 超卖(+2)")
        elif rsi > 75:
            tech_score += 1
            tech_details.append(f"RSI {rsi:.1f} 严重超买(+1)")
    else:
        tech_details.append("RSI无数据(0)")

    # MACD信号（满分4分）
    if macd_signal == 'golden_cross':
        tech_score += 4
        tech_details.append("MACD金叉(+4)")
    elif macd_signal == 'death_cross':
        tech_score += 0
        tech_details.append("MACD死叉(+0)")
    elif macd_signal == 'divergence':
        tech_score += 2
        tech_details.append("MACD背离(+2)")
    else:
        tech_score += 2
        tech_details.append("MACD中性(+2)")

    # 量能配合（满分5分）
    if vol_ratio >= 2.0:
        tech_score += 5
        tech_details.append(f"量比{vol_ratio:.1f} 显著放量(+5)")
    elif vol_ratio >= 1.5:
        tech_score += 4
        tech_details.append(f"量比{vol_ratio:.1f} 温和放量(+4)")
    elif vol_ratio >= 1.0:
        tech_score += 3
        tech_details.append(f"量比{vol_ratio:.1f} 正常(+3)")
    elif vol_ratio >= 0.5:
        tech_score += 1
        tech_details.append(f"量比{vol_ratio:.1f} 缩量(+1)")
    else:
        tech_details.append(f"量比{vol_ratio:.1f} 严重缩量(+0)")

    # 诱多/诱空检测（满分-5~0分，扣分项）
    bait_score = 0
    if price > 0 and ma20 > 0 and net_mf != 0:
        price_vs_ma20 = (price - ma20) / ma20 * 100
        # 诱多: 价格上涨但主力在卖
        if price_vs_ma20 > 2 and net_mf < -1000:
            penalty = min(5, int(abs(net_mf) / 1000))
            bait_score -= penalty
            tech_details.append(f"诱多警告! 价涨{price_vs_ma20:.1f}%但主力流出{net_mf:.0f}万(-{penalty})")
        # 诱空: 价格下跌但主力在买
        elif price_vs_ma20 < -2 and net_mf > 1000:
            bait_score += 2
            tech_details.append(f"疑似吸筹: 价跌{abs(price_vs_ma20):.1f}%但主力流入{net_mf:.0f}万(+2)")
        # 高位缩量涨
        if price_vs_ma20 > 8 and vol_ratio < 0.5:
            bait_score -= 3
            tech_details.append(f"高位缩量拉涨,疑似诱多出货(-3)")
    tech_score += bait_score

    result['technical'] = min(30, max(0, tech_score))
    result['details']['technical'] = tech_details

    # ═══════════════════════════════════════════════════════
    # 2. 资金流向评分（满分25分）
    # ═══════════════════════════════════════════════════════
    fund_score = 0
    fund_details = []

    # 当日主力净流入（满分12分）
    if net_mf > 5000:
        fund_score += 12
        fund_details.append(f"当日主力净流入{net_mf:.0f}万(+12)")
    elif net_mf > 2000:
        fund_score += 9
        fund_details.append(f"当日主力净流入{net_mf:.0f}万(+9)")
    elif net_mf > 1000:
        fund_score += 6
        fund_details.append(f"当日主力净流入{net_mf:.0f}万(+6)")
    elif net_mf > 0:
        fund_score += 3
        fund_details.append(f"当日主力净流入{net_mf:.0f}万(+3)")
    elif net_mf > -1000:
        fund_score += 1
        fund_details.append(f"当日主力微流出{net_mf:.0f}万(+1)")
    elif net_mf > -5000:
        fund_score += 0
        fund_details.append(f"当日主力流出{net_mf:.0f}万(+0)")
    else:
        fund_score -= 3
        fund_details.append(f"当日主力大流出{net_mf:.0f}万(-3)")

    # 5日主力净流入趋势（满分8分）
    if net_mf_5d > 10000:
        fund_score += 8
        fund_details.append(f"5日主力净流入{net_mf_5d:.0f}万(+8)")
    elif net_mf_5d > 5000:
        fund_score += 6
        fund_details.append(f"5日主力净流入{net_mf_5d:.0f}万(+6)")
    elif net_mf_5d > 0:
        fund_score += 3
        fund_details.append(f"5日主力净流入{net_mf_5d:.0f}万(+3)")
    elif net_mf_5d > -5000:
        fund_score += 0
        fund_details.append(f"5日主力微流出{net_mf_5d:.0f}万(+0)")
    else:
        fund_score -= 2
        fund_details.append(f"5日主力流出{net_mf_5d:.0f}万(-2)")

    # 换手率配合（满分5分）
    if 3 <= turnover <= 10:
        fund_score += 5
        fund_details.append(f"换手{turnover:.1f}% 活跃(+5)")
    elif 1.5 <= turnover < 3:
        fund_score += 3
        fund_details.append(f"换手{turnover:.1f}% 温和(+3)")
    elif turnover > 10:
        fund_score += 2
        fund_details.append(f"换手{turnover:.1f}% 过高(+2)")
    elif turnover >= 0.5:
        fund_score += 1
        fund_details.append(f"换手{turnover:.1f}% 低迷(+1)")
    else:
        fund_details.append(f"换手{turnover:.1f}% 极度低迷(+0)")

    result['fund'] = max(0, min(25, fund_score))
    result['details']['fund'] = fund_details

    # ═══════════════════════════════════════════════════════
    # 3. 板块热度评分（满分20分）
    # ═══════════════════════════════════════════════════════
    sector_score = 0
    sector_details = []

    if sector_change > 5:
        sector_score += 15
        sector_details.append(f"板块大涨{sector_change:.1f}%(+15)")
    elif sector_change > 3:
        sector_score += 12
        sector_details.append(f"板块强势{sector_change:.1f}%(+12)")
    elif sector_change > 1:
        sector_score += 8
        sector_details.append(f"板块向好{sector_change:.1f}%(+8)")
    elif sector_change > 0:
        sector_score += 4
        sector_details.append(f"板块微涨{sector_change:.1f}%(+4)")
    elif sector_change > -2:
        sector_score += 1
        sector_details.append(f"板块微跌{sector_change:.1f}%(+1)")
    elif sector_change > -5:
        sector_score += 0
        sector_details.append(f"板块弱势{sector_change:.1f}%(+0)")
    else:
        sector_score -= 3
        sector_details.append(f"板块大跌{sector_change:.1f}%(-3)")

    # 个股在板块中的相对强度（简化用板块涨幅体现，满分5分）
    if sector_change > 0:
        sector_score += 5
        sector_details.append("板块正向(+5)")
    else:
        sector_details.append("板块弱势(+0)")

    result['sector'] = max(0, min(20, sector_score))
    result['details']['sector'] = sector_details

    # ═══════════════════════════════════════════════════════
    # 4. 大盘配合评分（满分15分）
    # ═══════════════════════════════════════════════════════
    market_score = 0
    market_details = []

    if market_avg_change > 1.5:
        market_score += 12
        market_details.append(f"大盘强势+{market_avg_change:.1f}%(+12)")
    elif market_avg_change > 0.5:
        market_score += 8
        market_details.append(f"大盘向好+{market_avg_change:.1f}%(+8)")
    elif market_avg_change > 0:
        market_score += 4
        market_details.append(f"大盘微红+{market_avg_change:.1f}%(+4)")
    elif market_avg_change > -1:
        market_score += 1
        market_details.append(f"大盘微绿{market_avg_change:.1f}%(+1)")
    elif market_avg_change > -2:
        market_score += 0
        market_details.append(f"大盘弱势{market_avg_change:.1f}%(+0)")
    else:
        market_score -= 3
        market_details.append(f"大盘暴跌{market_avg_change:.1f}%(-3)")

    # 普涨度（满分3分）
    if up_count > down_count * 3:
        market_score += 3
        market_details.append(f"普涨({up_count}:{down_count})(+3)")
    elif up_count > down_count:
        market_score += 2
        market_details.append(f"涨多跌少({up_count}:{down_count})(+2)")
    elif up_count == down_count:
        market_score += 1
        market_details.append(f"涨跌均衡({up_count}:{down_count})(+1)")
    else:
        market_details.append(f"跌多涨少({up_count}:{down_count})(+0)")

    result['market'] = max(-5, min(15, market_score))
    result['details']['market'] = market_details

    # ═══════════════════════════════════════════════════════
    # 5. 情绪评分（满分10分）
    # ═══════════════════════════════════════════════════════
    sentiment_score = 0
    sentiment_details = []

    # 涨停家数
    if up_count > 100:
        sentiment_score += 5
        sentiment_details.append(f"涨停{up_count}家(+5)")
    elif up_count > 50:
        sentiment_score += 3
        sentiment_details.append(f"涨停{up_count}家(+3)")
    elif up_count > 20:
        sentiment_score += 1
        sentiment_details.append(f"涨停{up_count}家(+1)")
    else:
        sentiment_details.append(f"涨停{up_count}家(+0)")

    # 跌停对比
    if down_count > up_count:
        sentiment_score -= 3
        sentiment_details.append(f"跌停多于涨停({down_count}>{up_count})(-3)")
    elif down_count > 20:
        sentiment_score -= 2
        sentiment_details.append(f"跌停{down_count}家(-2)")

    # 市场情绪
    if up_count > 200:
        sentiment_score += 5
        sentiment_details.append("市场情绪极度乐观(+5)")
    elif up_count > 100:
        sentiment_score += 3
        sentiment_details.append("市场情绪积极(+3)")
    elif up_count > 50:
        sentiment_score += 1
        sentiment_details.append("市场情绪温和(+1)")
    else:
        sentiment_details.append("市场情绪低迷(+0)")

    result['sentiment'] = max(-5, min(10, sentiment_score))
    result['details']['sentiment'] = sentiment_details

    # ═══════════════════════════════════════════════════════
    # 总分计算
    # ═══════════════════════════════════════════════════════
    total = result['technical'] + result['fund'] + result['sector'] + result['market'] + result['sentiment']
    result['total'] = max(0, min(100, total))

    # 建议
    total = result['total']
    if total >= 80:
        result['suggestion'] = '【强烈推荐】五维共振，具备建仓条件'
    elif total >= 60:
        result['suggestion'] = '【可以关注】有建仓价值，建议结合盘口择机入场'
    elif total >= 40:
        result['suggestion'] = '【观望】信号不明确，等待更好时机'
    elif total >= 20:
        result['suggestion'] = '【回避】风险大于机会，不建议介入'
    else:
        result['suggestion'] = '【强烈回避】空仓为上，规避风险'

    return result


def format_score_report(score_dict, stock_name=''):
    """格式化评分报告（100分制）"""
    lines = []
    if stock_name:
        lines.append(f'\n[五维评分] {stock_name}')
    else:
        lines.append('\n[五维评分]')
    lines.append('=' * 50)
    lines.append(f"技术形态: {score_dict['technical']:>3}/30  {' '.join(score_dict.get('details', {}).get('technical', []))}")
    lines.append(f"资金流向: {score_dict['fund']:>3}/25  {' '.join(score_dict.get('details', {}).get('fund', []))}")
    lines.append(f"板块热度: {score_dict['sector']:>3}/20  {' '.join(score_dict.get('details', {}).get('sector', []))}")
    lines.append(f"大盘配合: {score_dict['market']:>3}/15  {' '.join(score_dict.get('details', {}).get('market', []))}")
    lines.append(f"市场情绪: {score_dict['sentiment']:>3}/10  {' '.join(score_dict.get('details', {}).get('sentiment', []))}")
    lines.append('-' * 50)
    lines.append(f"总分: {score_dict['total']}/100")
    lines.append(f"建议: {score_dict['suggestion']}")
    return '\n'.join(lines)


# 测试
if __name__ == '__main__':
    # 测试案例：强势股票
    score = calculate_five_dimension_score(
        price=10.5, ma5=10.2, ma10=10.0, ma20=9.8, ma60=9.5,
        net_mf=8000, net_mf_5d=25000, turnover=5.5,
        sector_change=3.5,
        market_avg_change=0.8,
        up_count=80, down_count=20,
        rsi=55, macd_signal='golden_cross', vol_ratio=2.5
    )
    print(format_score_report(score, '测试股票'))
    print()

    # 测试案例：弱势股票
    score2 = calculate_five_dimension_score(
        price=8.5, ma5=9.0, ma10=9.2, ma20=9.5, ma60=10.0,
        net_mf=-3000, net_mf_5d=-15000, turnover=1.2,
        sector_change=-2.5,
        market_avg_change=-1.2,
        up_count=15, down_count=60,
        rsi=28, macd_signal='death_cross', vol_ratio=0.6
    )
    print(format_score_report(score2, '弱势测试'))
