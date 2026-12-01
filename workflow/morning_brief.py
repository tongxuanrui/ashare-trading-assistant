#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
盘前简报工作流 - 新格式（无表格，纯文本+emoji）

生成时间: 每天 09:00
推送内容: 大盘环境 + 持仓股状态 + 监控池机会
"""

import sys
import os
import io

# 修复 Windows 编码
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

sys.path.insert(0, r'.')
os.chdir(r'.')

from datetime import datetime, timedelta
from core.tushare_client import ts_call
from notify.feishu import send_to_feishu

# ============ 配置 ============

def get_holdings_from_db():
    """从数据库读取持仓"""
    try:
        from core.database import get_all_current_holdings
        holdings = get_all_current_holdings()
        return [(h['code'], h['name'], h['cost_price'], h.get('stop_loss')) for h in holdings]
    except Exception:
        return []

def get_watchlist_from_db():
    """从数据库读取监控池"""
    try:
        from core.database import get_watchlist_codes
        codes = get_watchlist_codes()
        # 获取名称
        result = []
        for code in codes:
            try:
                df = ts_call('stock_basic', ts_code=code, fields='ts_code,name')
                if not df.empty:
                    result.append((code, df.iloc[0]['name']))
            except Exception:
                result.append((code, code))
        return result
    except Exception:
        return []

# 三大指数
INDICES = [
    ('000001.SH', '上证指数'),
    ('399001.SZ', '深证成指'),
    ('399006.SZ', '创业板指'),
]


def get_last_trade_date():
    """获取最近交易日"""
    today = datetime.now().strftime('%Y%m%d')
    df = ts_call('trade_cal', exchange='SSE', start_date=today, end_date=today)
    if not df.empty and df.iloc[0]['is_open'] == 1:
        return today
    # 找最近交易日
    start = (datetime.now() - timedelta(days=10)).strftime('%Y%m%d')
    df = ts_call('trade_cal', exchange='SSE', start_date=start, end_date=today)
    open_days = df[df['is_open'] == 1].sort_values('cal_date', ascending=False)
    return open_days.iloc[0]['cal_date'] if not open_days.empty else today


def format_index_section(trade_date):
    """格式化大盘环境部分"""
    lines = []
    lines.append("**🏛️ 大盘环境**")
    lines.append("")
    
    total_change = 0
    for code, name in INDICES:
        df = ts_call('index_daily', ts_code=code, start_date=trade_date, end_date=trade_date)
        if not df.empty:
            close = df.iloc[0]['close']
            change = df.iloc[0]['pct_chg']
            total_change += change
            emoji = '📈' if change > 0 else '📉'
            lines.append(f"{emoji} **{name}**: {close:.2f} ({change:+.2f}%)")
    
    avg_change = total_change / 3 if INDICES else 0
    if avg_change > 0.5:
        mood = '🟢 大盘偏强'
    elif avg_change > -0.5:
        mood = '🟡 大盘震荡'
    else:
        mood = '🔴 大盘偏弱'
    
    lines.append(f"\n市场情绪: {mood}")
    return '\n'.join(lines)


def format_holding_section(trade_date):
    """格式化持仓股部分"""
    lines = []
    lines.append("**💼 持仓股状态**")
    lines.append("")
    
    for code, name, cost, stop in HOLDINGS:
        df = ts_call('daily', ts_code=code, start_date=trade_date, end_date=trade_date)
        mf = ts_call('moneyflow', ts_code=code, trade_date=trade_date)
        
        if df.empty:
            continue
            
        close = df.iloc[0]['close']
        change = df.iloc[0]['pct_chg']
        pnl = (close - cost) / cost * 100
        emoji = '📈' if change > 0 else '📉'
        pnl_emoji = '🟢' if pnl > 0 else '🔴'
        
        # 状态判断
        if close >= cost * 1.02:
            status = "✅ 盈利"
        elif close <= stop:
            status = "⚠️ 触及止损"
        elif abs(close - cost) / cost < 0.02:
            status = "🟡 接近成本"
        else:
            status = f"{pnl_emoji} 浮亏"
        
        # 资金流向
        main_in = 0
        if not mf.empty:
            main_in = mf.iloc[0].get('net_mf_amount', 0) / 10000
        
        lines.append(f"**{name}** ({code}) {emoji} {close:.2f} ({change:+.2f}%)")
        lines.append(f"{pnl_emoji} 成本{cost} 浮盈{pnl:+.2f}% | 止损{stop}")
        lines.append(f"💰 主力净流入: {main_in:+.1f}万")
        lines.append(f"📊 状态: {status}")
        lines.append("")
    
    return '\n'.join(lines)


def format_watchlist_section(trade_date):
    """格式化监控池部分"""
    lines = []
    lines.append("**👁️ 监控池机会**")
    lines.append("")
    
    for code, name in WATCHLIST:
        df = ts_call('daily', ts_code=code, start_date=trade_date, end_date=trade_date)
        if df.empty:
            continue
            
        close = df.iloc[0]['close']
        change = df.iloc[0]['pct_chg']
        emoji = '📈' if change > 0 else '📉'
        
        # 备注
        if change > 2:
            note = "🔥 强势上涨"
        elif change < -3:
            note = "👀 超跌关注"
        elif change < -1:
            note = "📉 回调中"
        else:
            note = ""
        
        lines.append(f"{emoji} **{name}** ({code}) {close:.2f} ({change:+.2f}%) {note}")
    
    return '\n'.join(lines)


def generate_brief(trade_date=None):
    """生成完整盘前简报"""
    if trade_date is None:
        trade_date = get_last_trade_date()
    
    today = datetime.now().strftime('%Y-%m-%d')
    now = datetime.now().strftime('%H:%M:%S')
    
    sections = [
        f"📈 {today} 盘前简报",
        "",
        format_index_section(trade_date),
        "",
        "---",
        "",
        format_holding_section(trade_date),
        "---",
        "",
        format_watchlist_section(trade_date),
        "",
        "---",
        "",
        f"⏰ 生成时间: {now} | 09:30开盘后继续监控",
    ]
    
    return '\n'.join(sections)


def main():
    """主函数"""
    trade_date = get_last_trade_date()
    brief = generate_brief(trade_date)
    
    # 打印到控制台
    print(brief)
    
    # 推送到飞书
    try:
        send_to_feishu(brief)
        print("\n✅ 已推送到飞书")
    except Exception as e:
        print(f"\n❌ 推送失败: {e}")
    
    return brief


if __name__ == '__main__':
    main()
