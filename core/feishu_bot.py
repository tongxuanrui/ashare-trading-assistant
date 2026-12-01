"""
飞书机器人推送模块

通过飞书 webhook 发送消息到多个群
配置从数据库读取，避免硬编码
"""
import os
import json
import logging
import requests
from core.notification_gateway import enqueue_payload, is_managed_webhook
from pathlib import Path
from datetime import datetime

logger = logging.getLogger(__name__)


def load_feishu_config():
    """从数据库加载飞书群组配置
    
    Returns:
        dict: {group_key: {name, webhook, chat_id, push_types, ...}}
    """
    try:
        from core.database import get_feishu_groups
        groups = get_feishu_groups(active_only=True)
        return {g['group_key']: g for g in groups}
    except Exception as e:
        logger.error(f"从数据库加载飞书配置失败: {e}")
        return {}


def get_webhook_url(group: str = "default"):
    """获取指定群的 webhook 地址
    
    Args:
        group: 群组标识 (default/caizhaojinbao/...)
        
    Returns:
        str: webhook URL 或 None
    """
    config = load_feishu_config()
    
    if group in config:
        return config[group].get('webhook')
    
    # 回退到默认
    if 'default' in config:
        return config['default'].get('webhook')
    
    # 最后尝试环境变量
    return os.environ.get("FEISHU_WEBHOOK")


def get_all_groups_for_push(push_type: str = None) -> list:
    """获取所有启用的群组标识
    
    Args:
        push_type: 可选，按推送类型过滤 (alert/summary/news)
        
    Returns:
        list: 群组标识列表
    """
    try:
        from core.database import get_groups_for_push
        
        if push_type:
            groups = get_groups_for_push(push_type)
            return [g['group_key'] for g in groups]
        else:
            from core.database import get_feishu_groups
            groups = get_feishu_groups(active_only=True)
            return [g['group_key'] for g in groups]
    except Exception as e:
        logger.error(f"获取推送群组失败: {e}")
        return ['default']  # 回退到默认


def send_text_message(content: str, group: str = "default") -> bool:
    """
    发送纯文本消息到飞书
    
    Args:
        content: 消息内容
        group: 目标群组 (default/caizhaojinbao/...)
        
    Returns:
        bool: 发送是否成功
    """
    webhook = get_webhook_url(group)
    if not webhook:
        logger.error(f"飞书 webhook 未配置: {group}")
        return False
    
    payload = {
        "msg_type": "text",
        "content": {
            "text": content
        }
    }
    if is_managed_webhook(webhook):
        return enqueue_payload(
            payload, source="core.feishu_bot", event_type="text", metadata={"group": group}
        )
    
    try:
        response = requests.post(
            webhook,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=10
        )
        response.raise_for_status()
        result = response.json()
        
        if result.get("code") == 0:
            logger.info(f"飞书消息发送成功: {group}")
            return True
        else:
            logger.error(f"飞书消息发送失败: {group} - {result.get('msg')}")
            return False
    except Exception as e:
        logger.error(f"飞书消息发送异常: {group} - {e}")
        return False


def send_text_to_groups(content: str, groups: list = None) -> dict:
    """
    发送文本消息到多个群
    
    Args:
        content: 消息内容
        groups: 目标群组列表，None表示发送到所有启用的群
        
    Returns:
        dict: 各群发送结果
    """
    if groups is None:
        groups = get_all_groups_for_push()
    
    results = {}
    for group in groups:
        results[group] = send_text_message(content, group)
    
    return results


def send_rich_message(title: str, content: str, source: str = None, 
                      impact_score: int = None, related_stocks: list = None,
                      group: str = "default") -> bool:
    """
    发送富文本消息（卡片格式）到飞书
    
    Args:
        title: 标题
        content: 内容
        source: 来源
        impact_score: 影响力分数
        related_stocks: 相关股票列表
        group: 目标群组
        
    Returns:
        bool: 发送是否成功
    """
    webhook = get_webhook_url(group)
    if not webhook:
        logger.error(f"飞书 webhook 未配置: {group}")
        return False
    
    # 构建卡片内容
    elements = []
    
    # 标题
    header_text = title
    if impact_score is not None:
        if impact_score >= 80:
            header_text = f"🚨 {title}"
        elif impact_score >= 70:
            header_text = f"📢 {title}"
        elif impact_score >= 60:
            header_text = f"📰 {title}"
    
    # 内容
    elements.append({
        "tag": "div",
        "text": {
            "tag": "lark_md",
            "content": content[:500]  # 限制长度
        }
    })
    
    # 分隔线
    elements.append({"tag": "hr"})
    
    # 底部信息
    footer_items = []
    if source:
        footer_items.append(f"**来源:** {source}")
    if impact_score is not None:
        footer_items.append(f"**影响力:** {impact_score}/100")
    if related_stocks:
        footer_items.append(f"**相关股票:** {', '.join(related_stocks)}")
    
    if footer_items:
        elements.append({
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": " | ".join(footer_items)
            }
        })
    
    # 卡片颜色
    header_color = "blue"
    if impact_score:
        if impact_score >= 80:
            header_color = "red"
        elif impact_score >= 70:
            header_color = "orange"
        elif impact_score >= 60:
            header_color = "yellow"
    
    payload = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": header_text
                },
                "template": header_color
            },
            "elements": elements
        }
    }
    if is_managed_webhook(webhook):
        return enqueue_payload(
            payload, source="core.feishu_bot", event_type="rich", metadata={"group": group}
        )
    
    try:
        response = requests.post(
            webhook,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=10
        )
        response.raise_for_status()
        result = response.json()
        
        if result.get("code") == 0:
            logger.info(f"飞书卡片消息发送成功: {group}")
            return True
        else:
            logger.error(f"飞书卡片消息发送失败: {group} - {result.get('msg')}")
            return False
    except Exception as e:
        logger.error(f"飞书卡片消息发送异常: {group} - {e}")
        return False


def send_card_message(card: dict, group: str = 'default'):
    """发送卡片消息到指定群 (兼容 heartbeat_tasks.task_market_monitor)"""
    return send_card_to_groups(card.get('header',''), card.get('elements',''), groups=[group])


def send_card_to_groups(title: str, content: str, groups: list = None,
                        source: str = None, impact_score: int = None, 
                        related_stocks: list = None) -> dict:
    """
    发送卡片消息到多个群
    
    Args:
        title: 标题
        content: 内容
        groups: 目标群组列表，None表示发送到所有启用的群
        source: 来源
        impact_score: 影响力分数
        related_stocks: 相关股票列表
        
    Returns:
        dict: 各群发送结果
    """
    if groups is None:
        groups = get_all_groups_for_push()
    
    results = {}
    for group in groups:
        results[group] = send_rich_message(
            title=title,
            content=content,
            source=source,
            impact_score=impact_score,
            related_stocks=related_stocks,
            group=group
        )
    
    return results


def send_card_batch(title: str, news_list: list, source: str = "财联社",
                   show_impact_score: bool = True, show_related_stocks: bool = True,
                   group: str = "default") -> bool:
    """
    发送聚合卡片消息（多条新闻合并为一个卡片）
    
    Args:
        title: 卡片标题（如"财联社 快讯 (3条)"）
        news_list: 新闻列表，每项为 dict 包含 title, time, impact_score, related_stocks
        source: 来源
        show_impact_score: 是否显示影响力分数
        show_related_stocks: 是否显示关联股票
        group: 目标群组
        
    Returns:
        bool: 发送是否成功
    """
    webhook = get_webhook_url(group)
    if not webhook:
        logger.error(f"飞书 webhook 未配置: {group}")
        return False
    
    if not news_list:
        return True
    
    # 构建卡片内容
    elements = []
    all_stocks = set()
    total_impact = 0
    
    for i, news in enumerate(news_list, 1):
        news_title = news.get('title', '')
        news_summary = news.get('summary', '')
        pub_time = news.get('time', '--:--')
        impact = news.get('impact_score', 75) or 75
        stocks = news.get('related_stocks', [])
        
        total_impact += impact
        if stocks:
            all_stocks.update(stocks)
        
        # 判断重要性级别
        is_major = any(kw in news_title for kw in ['央行', '证监会', '美联储', '降准', '降息'])
        level_emoji = "🔴" if is_major else "🟠"
        
        # 构建单条新闻行（根据配置显示）
        stock_str = ""
        if show_related_stocks and stocks:
            stock_str = f" | 关联: `{'` `'.join(stocks)}`"
        
        impact_str = f" | 影响力: {impact}/100" if show_impact_score else ""
        
        # 标题行
        news_line = f"**{i}.** {level_emoji} 【{news_title}】\n⏰ {pub_time}{impact_str}{stock_str}"
        
        elements.append({
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": news_line
            }
        })
        
        # 添加摘要（如果有）
        if news_summary:
            # 限制摘要长度
            summary_text = news_summary[:80] + "..." if len(news_summary) > 80 else news_summary
            elements.append({
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"> 💡 {summary_text}"
                }
            })
        
        # 新闻之间加空行（除了最后一条）
        if i < len(news_list):
            elements.append({
                "tag": "div",
                "text": {
                    "tag": "plain_text",
                    "content": " "
                }
            })
    
    # 分隔线
    elements.append({"tag": "hr"})
    
    # 底部汇总
    avg_impact = int(total_impact / len(news_list)) if news_list else 75
    level_text = "🔴 重大" if avg_impact >= 80 else "🟠 重要"
    
    footer_content = f"📅 {datetime.now().strftime('%Y-%m-%d')} | {level_text}"
    if show_impact_score:
        footer_content += f" | 平均影响力: {avg_impact}/100"
    if show_related_stocks and all_stocks:
        footer_content += f"\n`{'` `'.join(sorted(all_stocks))}`"
    
    elements.append({
        "tag": "div",
        "text": {
            "tag": "lark_md",
            "content": footer_content
        }
    })
    
    # 卡片颜色
    header_color = "blue"
    if avg_impact >= 80:
        header_color = "red"
    elif avg_impact >= 70:
        header_color = "orange"
    elif avg_impact >= 60:
        header_color = "yellow"
    
    payload = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": title
                },
                "template": header_color
            },
            "elements": elements
        }
    }
    if is_managed_webhook(webhook):
        return enqueue_payload(
            payload, source="core.feishu_bot", event_type="news_batch", metadata={"group": group}
        )
    
    try:
        response = requests.post(
            webhook,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=10
        )
        response.raise_for_status()
        result = response.json()
        
        if result.get("code") == 0:
            logger.info(f"飞书聚合卡片发送成功: {group} - {title}")
            return True
        else:
            logger.error(f"飞书聚合卡片发送失败: {group} - {result.get('msg')}")
            return False
    except Exception as e:
        logger.error(f"飞书聚合卡片发送异常: {group} - {e}")
        return False


def send_card_batch_to_groups(title: str, news_list: list, groups: list = None,
                              source: str = "财联社", show_impact_score: bool = True,
                              show_related_stocks: bool = True) -> dict:
    """
    发送聚合卡片消息到多个群
    
    Args:
        title: 卡片标题
        news_list: 新闻列表
        groups: 目标群组列表，None表示发送到所有启用的群
        source: 来源
        show_impact_score: 是否显示影响力分数
        show_related_stocks: 是否显示关联股票
        
    Returns:
        dict: 各群发送结果
    """
    if groups is None:
        groups = get_all_groups_for_push('news')
    
    results = {}
    for group in groups:
        results[group] = send_card_batch(
            title=title,
            news_list=news_list,
            source=source,
            show_impact_score=show_impact_score,
            show_related_stocks=show_related_stocks,
            group=group
        )
    
    return results


# ============== 盘中监控专用推送函数 ==============

def send_market_alert(alert_type: str, stock_code: str, stock_name: str,
                      current_price: float, change_pct: float,
                      message: str, groups: list = None):
    """
    发送盘中监控预警到多个群
    
    Args:
        alert_type: 预警类型 (涨幅/跌幅/止损/加仓等)
        stock_code: 股票代码
        stock_name: 股票名称
        current_price: 当前价格
        change_pct: 涨跌幅
        message: 预警消息
        groups: 目标群组，默认发送到所有启用 alert 的群
    """
    # 构建预警消息
    emoji = "📈" if change_pct > 0 else "📉"
    title = f"{emoji} {stock_name}({stock_code}) {alert_type}"
    
    content = f"""━━━━━━━━━━━━━━━━━━━━━
现价: {current_price:.2f}  涨跌: {change_pct:+.2f}%
━━━━━━━━━━━━━━━━━━━━━
{message}"""
    
    # 发送到多个群
    if groups is None:
        groups = get_all_groups_for_push('alert')
    
    return send_card_to_groups(
        title=title,
        content=content,
        groups=groups,
        impact_score=75 if abs(change_pct) > 5 else 60
    )


def send_market_summary(summary_type: str, content: str, groups: list = None):
    """
    发送盘中监控汇总到多个群
    
    Args:
        summary_type: 汇总类型 (盘前简报/午间小结/收盘复盘)
        content: 汇总内容
        groups: 目标群组，默认发送到所有启用 summary 的群
    """
    emoji_map = {
        "盘前简报": "📅",
        "午间小结": "☀️",
        "收盘复盘": "📊"
    }
    
    emoji = emoji_map.get(summary_type, "📋")
    title = f"{emoji} {datetime.now().strftime('%Y-%m-%d')} {summary_type}"
    
    if groups is None:
        groups = get_all_groups_for_push('summary')
    
    return send_text_to_groups(content, groups)


# ============== 配置管理命令行工具 ==============

if __name__ == '__main__':
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python feishu_bot.py <command> [args...]")
        print("")
        print("Commands:")
        print("  list                    列出所有群组")
        print("  add <key> <name> <webhook> [chat_id]  添加群组")
        print("  update <key> <field> <value>          更新群组")
        print("  delete <key>            删除群组")
        print("  test <key>              测试发送消息")
        print("  init                    初始化默认群组")
        sys.exit(1)
    
    command = sys.argv[1]
    
    if command == 'list':
        from core.database import get_feishu_groups
        groups = get_feishu_groups(active_only=False)
        print(f"\n{'Group Key':<20} {'Name':<15} {'Active':<8} {'Push Types'}")
        print("-" * 70)
        for g in groups:
            push_types = ', '.join(g.get('push_types', []))
            print(f"{g['group_key']:<20} {g['name']:<15} {'Yes' if g['is_active'] else 'No':<8} {push_types}")
    
    elif command == 'add' and len(sys.argv) >= 5:
        from core.database import add_feishu_group
        key, name, webhook = sys.argv[2], sys.argv[3], sys.argv[4]
        chat_id = sys.argv[5] if len(sys.argv) > 5 else None
        
        if add_feishu_group(key, name, webhook, chat_id):
            print(f"✅ 添加成功: {key}")
        else:
            print(f"❌ 添加失败: {key}")
    
    elif command == 'update' and len(sys.argv) >= 5:
        from core.database import update_feishu_group
        key, field, value = sys.argv[2], sys.argv[3], sys.argv[4]
        
        if update_feishu_group(key, **{field: value}):
            print(f"✅ 更新成功: {key}.{field} = {value}")
        else:
            print(f"❌ 更新失败: {key}")
    
    elif command == 'delete' and len(sys.argv) >= 3:
        from core.database import delete_feishu_group
        key = sys.argv[2]
        
        if delete_feishu_group(key):
            print(f"✅ 删除成功: {key}")
        else:
            print(f"❌ 删除失败: {key}")
    
    elif command == 'test' and len(sys.argv) >= 3:
        key = sys.argv[2]
        result = send_text_message(f"🧪 测试消息\n━━━━━━━━━━━━━━━━━━━━━\n这是一条测试消息，验证群组 {key} 的配置", key)
        print(f"{'✅' if result else '❌'} 测试结果: {key}")
    
    elif command == 'init':
        from core.database import init_feishu_groups
        init_feishu_groups()
        print("✅ 初始化完成")
    
    else:
        print(f"Unknown command: {command}")
        sys.exit(1)
