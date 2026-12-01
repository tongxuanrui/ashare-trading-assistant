#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一飞书推送模块 — 合并 feishu_push + feishu_bot 所有推送能力
"""

import os
import sys
import json
import requests
from core.notification_gateway import enqueue_payload, is_managed_webhook
from pathlib import Path
from datetime import datetime

# 配置
WORKSPACE = Path(__file__).parent.parent.resolve()
PICKS_DIR = WORKSPACE / 'memory' / 'stock-picks'
FEISHU_WEBHOOK = os.getenv('FEISHU_WEBHOOK', '')


# ────────────────── 底层通用发送 ──────────────────

def send_text(text):
    """发送纯文本消息"""
    if not FEISHU_WEBHOOK:
        print('[SKIP] FEISHU_WEBHOOK 未设置')
        return False
    payload = {"msg_type": "text", "content": {"text": text}}
    if is_managed_webhook(FEISHU_WEBHOOK):
        return enqueue_payload(payload, source="notify.feishu", event_type="text")
    try:
        resp = requests.post(FEISHU_WEBHOOK, json=payload, timeout=10)
        return resp.status_code == 200 and resp.json().get('code') == 0
    except Exception as e:
        print(f'[ERROR] 推送异常: {e}')
        return False


def send_card(title, content, color='blue'):
    """发送飞书卡片消息"""
    if not FEISHU_WEBHOOK:
        print('[SKIP] FEISHU_WEBHOOK 未设置')
        return False
    msg = {
        "msg_type": "interactive",
        "card": {
            "header": {"title": {"tag": "plain_text", "content": title}, "template": color},
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": content}}],
        },
    }
    if is_managed_webhook(FEISHU_WEBHOOK):
        return enqueue_payload(msg, source="notify.feishu", event_type="card")
    try:
        resp = requests.post(FEISHU_WEBHOOK, json=msg, timeout=10)
        ok = resp.status_code == 200 and resp.json().get('code') == 0
        if ok:
            print('[OK] 推送成功')
        else:
            print(f'[ERROR] 推送失败: {resp.text}')
        return ok
    except Exception as e:
        print(f'[ERROR] 推送异常: {e}')
        return False


# ────────────────── 业务推送（原 feishu_bot 能力） ──────────────────

def push_price_alert(ts_code, name, price, chg, reason):
    content = f"**{ts_code} {name}**\n\n当前价格: {price:.2f}元 ({chg:+.2f}%)\n预警原因: {reason}"
    return send_card('[ALERT] 价格异动', content, 'red')


def push_risk_alert(risk_stocks):
    content = ""
    for stock in risk_stocks:
        content += f"**{stock['code']}** - {stock['price']:.2f}元\n"
        for risk in stock.get('risks', []):
            content += f"  {risk}\n"
        content += "\n"
    return send_card('[WARN] 风险预警', content, 'orange')


def push_circuit_alert(reason):
    return send_card('[CIRCUIT] 熔断触发', f"⚠️ {reason}\n\n建议今日停止交易", 'red')


def push_verify_report(report_text):
    return send_card('[VERIFY] 验证报告', report_text, 'green')


def push_alert(alert_text):
    return send_card('[ALERT]', alert_text, 'orange')


def push_daily_summary(summary_text):
    return send_card('[REPORT] 收盘简报', summary_text, 'blue')


def push_pick_result(pick_file):
    if not Path(pick_file).exists():
        return False
    content = Path(pick_file).read_text(encoding='utf-8')
    lines = content.split('\n')
    summary = "\n".join(line for line in lines[:20] if line.startswith('## ') or line.startswith('- '))
    return send_card('[REPORT] 选股结果', summary, 'blue')


# ────────────────── 选股推送（原 feishu_push 能力） ──────────────────

def load_latest_picks():
    """加载最新的选股结果"""
    if not PICKS_DIR.exists():
        return None, None

    md_files = sorted(PICKS_DIR.glob('*.md'), reverse=True)
    if not md_files:
        return None, None

    latest_file = md_files[0]
    trade_date = latest_file.stem

    with open(latest_file, 'r', encoding='utf-8') as f:
        content = f.read()

    return trade_date, content

def parse_picks(content):
    """解析选股结果"""
    lines = content.split('\n')
    strategies = {}
    top_picks = []

    current_strategy = None

    for line in lines:
        if line.startswith('## [REPORT] 今日精选'):
            current_strategy = '今日精选'
            strategies[current_strategy] = []
        elif line.startswith('## '):
            current_strategy = line.replace('## ', '').strip()
            if current_strategy not in strategies:
                strategies[current_strategy] = []
        elif line.startswith('- ') and current_strategy:
            stock_line = line.replace('- ', '').strip()
            strategies[current_strategy].append(stock_line)
            if current_strategy == '今日精选':
                top_picks.append(stock_line)

    return strategies, top_picks

def format_feishu_message(trade_date, strategies, top_picks):
    """格式化飞书消息"""
    msg = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"[REPORT] {trade_date} 选股结果"
                },
                "template": "blue"
            },
            "elements": []
        }
    }

    # 今日精选
    if top_picks:
        top_text = "**[TOP] 今日精选**\n\n"
        for pick in top_picks[:5]:
            top_text += f"{pick}\n"

        msg["card"]["elements"].append({
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": top_text
            }
        })

        msg["card"]["elements"].append({"tag": "hr"})

    # 各策略结果
    for strategy_name, stocks in strategies.items():
        if stocks:
            strategy_text = f"**{strategy_name}**\n"
            for stock in stocks[:3]:
                strategy_text += f"• {stock}\n"

            msg["card"]["elements"].append({
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": strategy_text
                }
            })

    # 底部时间
    msg["card"]["elements"].append({"tag": "hr"})
    msg["card"]["elements"].append({
        "tag": "div",
        "text": {
            "tag": "plain_text",
            "content": f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        }
    })

    return msg

def send_to_feishu(message):
    """发送到飞书"""
    if not FEISHU_WEBHOOK:
        print('FEISHU_WEBHOOK 未设置，跳过推送')
        return False

    if is_managed_webhook(FEISHU_WEBHOOK):
        return enqueue_payload(message, source="notify.feishu", event_type="stock_picks")
    try:
        response = requests.post(
            FEISHU_WEBHOOK,
            json=message,
            headers={'Content-Type': 'application/json'},
            timeout=10
        )

        if response.status_code == 200:
            result = response.json()
            if result.get('code') == 0:
                print('[OK] 推送成功')
                return True
            else:
                print(f'[ERROR] 推送失败: {result}')
                return False
        else:
            print(f'[ERROR] HTTP 错误: {response.status_code}')
            return False

    except Exception as e:
        print(f'[ERROR] 推送异常: {e}')
        return False

def main():
    print('开始推送选股结果到飞书...')

    trade_date, content = load_latest_picks()
    if not content:
        print('未找到选股结果')
        sys.exit(1)

    strategies, top_picks = parse_picks(content)
    message = format_feishu_message(trade_date, strategies, top_picks)

    success = send_to_feishu(message)
    sys.exit(0 if success else 1)


def send_stock_picks_card(data):
    """发送选股结果卡片（供 Agent 层调用）

    Args:
        data: dict with keys: date, total, strategies (list of {strategyName, count, stocks})
    """
    card = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": f"📊 {data.get('date', '')} 选股结果 (共{data.get('total', 0)}只)"},
                "template": "blue"
            },
            "elements": []
        }
    }

    for s in data.get('strategies', []):
        if s.get('count', 0) == 0:
            continue
        text = f"**{s.get('strategyName', '')}** ({s.get('count', 0)}只)\n"
        for stock in s.get('stocks', [])[:5]:
            name = stock.get('name', '')
            code = stock.get('code', '')
            price = stock.get('price', '')
            change = stock.get('change', '')
            text += f"• {name}({code}) ¥{price} {change:+.2f}%\n" if isinstance(change, (int, float)) else f"• {code} ¥{price}\n"

        card["card"]["elements"].append({
            "tag": "div",
            "text": {"tag": "lark_md", "content": text}
        })

    card["card"]["elements"].append({"tag": "hr"})
    card["card"]["elements"].append({
        "tag": "div",
        "text": {"tag": "plain_text", "content": f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"}
    })

    return send_to_feishu(card)


if __name__ == '__main__':
    main()
