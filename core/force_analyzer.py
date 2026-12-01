# -*- coding: utf-8 -*-
"""
主力行为分析引擎 v1.0
基于 L2四维数据 识别: 诱多/洗盘/出货/吸筹
"""
from typing import Dict, List, Optional


def analyze_main_force_behavior(
    trans_data: Dict,      # get_trans() 返回
    order_data: Dict = None,  # get_local_order_today() 返回
    flow_data: Dict = None,   # get_flow_summary() 返回
    lv2_data: Dict = None,    # get_level2_snapshot() 返回
    price_chg: float = 0,     # 今日涨跌%
    ma20_pct: float = 0,      # MA20偏离%
) -> Dict:
    """
    综合主力行为分析
    Returns:
        {behavior, confidence, signals, risks, action}
    """
    behavior = '未识别'
    confidence = 0
    signals = []
    risks = []
    
    t_net = trans_data.get('net_amt', 0) if trans_data else 0
    t_big = trans_data.get('big_net_amt', 0) if trans_data else 0
    t_bs = trans_data.get('bs_ratio', 0) if trans_data else 0
    window_scope = trans_data.get('window_scope') if trans_data else None
    if trans_data and window_scope not in (None, 'full_session_cumulative'):
        return {
            'behavior': '数据窗口不足',
            'confidence': 0,
            'signals': ['拒绝使用短时L2快照判断全天资金方向'],
            'risks': ['必须使用当日开盘以来累计成交及大小单拆分'],
            'action': '等待全天累计数据',
        }
    
    o_spoof = order_data.get('spoof_score', 0) if order_data else 0
    o_buy_ratio = order_data.get('buy_ratio', 0) if order_data else 0
    
    f_inst = flow_data.get('inst_net', 0) if flow_data else 0
    f_retail = flow_data.get('retail_net', 0) if flow_data else 0
    
    lv2_pressure = lv2_data.get('pressure', '') if lv2_data else ''
    lv2_ratio = lv2_data.get('bid_ask_ratio', 1) if lv2_data else 1
    
    # ========== 模式识别 ==========
    
    # 1. 诱多出货 (主力拆单拉高,散户接盘)
    if (price_chg > 3 and t_net < -3000 and t_big < -1000):
        behavior = '诱多出货'
        confidence = 85
        signals.append(f'价涨{price_chg:.0f}%但主力净卖{abs(t_net)/1e4:.0f}万')
        signals.append(f'大单净出{abs(t_big)/1e4:.0f}万(主力在卖)')
        risks.append('高位拉高出货,勿追!')
        if o_spoof >= 5:
            confidence = 95
            signals.append(f'拆单嫌疑分{o_spoof}/10! 主力拆单诱多')
    elif (price_chg > 0 and t_net < 0 and t_big < 0):
        behavior = '疑似诱多'
        confidence = 65
        signals.append(f'价微涨但资金流出{abs(t_net)/1e4:.0f}万')
    
    # 2. 洗盘吸筹 (散户卖,大单买)
    elif (t_net < 0 and t_big > 1000):
        behavior = '洗盘吸筹'
        confidence = 80
        signals.append(f'散户卖出{abs(t_net)/1e4:.0f}万,大单买入{t_big/1e4:.0f}万')
        if f_inst and f_inst > 500:
            signals.append(f'特大户净买{f_inst/1e4:.0f}万(主力吃货)')
            confidence = 90
        if price_chg < -2:
            signals.append(f'借下跌洗盘(价跌{abs(price_chg):.0f}%)')
        risks.append('可能继续洗盘,等企稳再进')
    
    # 3. 主力共振买入
    elif (t_net > 5000 and t_big > 2000):
        behavior = '主力共振买入'
        confidence = 85
        signals.append(f'整体+大单双买{abs(t_net)/1e4:.0f}万')
        if f_inst and f_inst > 2000:
            signals.append(f'特大户净买{f_inst/1e4:.0f}万')
            confidence = 92
        risks.append('追高风险,等回踩确认')
    
    # 4. 主力共振卖出
    elif (t_net < -5000 and t_big < -2000):
        behavior = '主力共振卖出'
        confidence = 85
        signals.append(f'整体+大单双卖{abs(t_net)/1e4:.0f}万')
        risks.append('主力在跑,勿接飞刀!')
        if price_chg > 0:
            signals.append(f'借反弹出货(价涨{price_chg:.0f}%)')
    
    # 5. 散户主导(主力观望)
    elif (abs(t_net) < 1000 and abs(t_big) < 500):
        behavior = '散户博弈'
        confidence = 50
        signals.append('大单和净额均小,主力未参与')
    
    # 6. 疑似对倒洗盘: 大单卖+整体买 或 大单买+整体卖(价不动)
    if abs(t_big) > 1000 and abs(t_net) > 2000:
        if (t_big > 0 and t_net < 0) or (t_big < 0 and t_net > 0):
            if abs(t_big) / max(abs(t_net), 1) > 0.5:  # 大单与整体方向相反且占比>50%
                if behavior == '散户博弈':
                    behavior = '疑似对倒洗盘'
                    confidence = 70
                    big_sign = '+' if t_big > 0 else ''
                    net_sign = '+' if t_net > 0 else ''
                    signals.append(f'大单{big_sign}{t_big/1e4:.0f}万 vs 整体{net_sign}{t_net/1e4:.0f}万方向相反')
                    risks.append('疑似对倒:主力左右手互倒洗盘')
    
    # ========== 四维增强 ==========
    
    # 委托面: 拆单标记
    if o_spoof >= 5:
        risks.append(f'委托拆单嫌疑(o_spoof={o_spoof}/10)')
    if o_spoof >= 3 and t_big < 0:
        behavior = '拆单出货' if behavior == '未识别' else behavior
        confidence = max(confidence, 80)
        signals.append(f'委托拆单{o_spoof}分 + 大单卖出 = 主力拆单出货')
    
    # 资金面: 主力vs散户背离
    if f_inst and f_retail:
        if f_inst > 2000 and f_retail < -1000:
            signals.append('主力吃货,散户恐慌(标准洗盘)')
        elif f_inst < -2000 and f_retail > 1000:
            signals.append('主力出货,散户接盘(危险信号!)')
            risks.append('散户接盘主力出逃!')
    
    # 盘口面: 买卖压力
    if lv2_pressure:
        if '卖盘强' in lv2_pressure and t_net < 0:
            risks.append('盘口卖压+资金流出=双重看空')
        elif '买盘强' in lv2_pressure and t_big > 1000:
            signals.append('盘口买盘厚+大单买入=积极信号')
    
    # 拆单买入检测: 大单小但净买强 → 可能是拆单 (P0#9修复)
    if t_net > 3000 and abs(t_big) < 500:
        if o_spoof >= 3:
            # 有拆单痕迹 + 净买强 = 主力拆单建仓
            if behavior == '散户博弈':
                behavior = '拆单建仓'
                confidence = 75
                signals.append(f'疑似拆单买入:净买{t_net/1e4:.0f}万但大单仅{t_big/1e4:.0f}万')
            else:
                signals.append(f'注意:大单小但总净买{t_net/1e4:.0f}万,可能拆单')
        elif o_spoof == 0:
            # 无拆单也标注:大单小可能只是大小单分布问题,不做反向判读
            signals.append(f'大单占比低,需观察委托密度')
    
    # ========== 综合判断 ==========
    if behavior == '洗盘吸筹' or behavior == '拆单建仓':
        action = '关注,等企稳信号'
    elif '诱多' in behavior:
        action = '坚决不碰'
    elif '卖出' in behavior:
        action = '回避'
    elif behavior == '主力共振买入':
        action = '可考虑,设止损'
    else:
        action = '观望'
    
    return {
        'behavior': behavior,
        'confidence': confidence,
        'signals': signals[:4],
        'risks': risks[:4],
        'action': action,
    }


def quick_behavior_report(trans: Dict, order: Dict = None, flow: Dict = None,
                          lv2: Dict = None, pct: float = 0, pma20: float = 0) -> str:
    """主力行为一句话报告"""
    r = analyze_main_force_behavior(trans, order, flow, lv2, pct, pma20)
    s = f"[{r['behavior']}](信心{r['confidence']}%) "
    if r['signals']:
        s += '| '.join(r['signals'][:2])
    return s
