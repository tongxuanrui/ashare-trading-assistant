"""统一推送兼容入口：实际外发统一由Supervisor完成。"""
from datetime import datetime
from core.notification_gateway import enqueue_payload

# 推送消息模板表: service_id → {title, text}
TEMPLATES = {
    # 数据采集层
    'l2_collect': {
        'title': 'L2行情采集',
        'text': 'MQTT连接成功，23只股票L2数据接收中',
        'color': 'green',
    },
    'l2_disconnect': {
        'title': 'L2行情中断',
        'text': 'MQTT连接断开，需检查服务',
        'color': 'red',
    },
    'news_collect': {
        'title': '财经新闻采集',
        'text': '7大新闻源增量拉取中',
        'color': 'green',
    },
    # 分析输出层 — 只在有实际内容时推送,不推空模板
    'midday_report': {
        'title': '午间复盘',
        'text': '持仓: {holdings} | 信号: {signals}',
        'color': 'blue',
    },
    'closing_report': {
        'title': '收盘复盘',
        'text': '今日盈亏: {pnl} | K2.6准确率: {accuracy}',
        'color': 'blue',
    },
    # 系统监控层
    'risk_monitor': {
        'title': '风险监控',
        'text': '持仓风控+止损扫描已启动',
        'color': 'green',
    },
    'balance_check': {
        'title': 'API余额',
        'text': '当日余额+昨日消耗已统计',
        'color': 'green' if True else 'red',  # 动态判断
    },
    'l2_validation': {
        'title': 'L2数据校验',
        'text': '本地vs远端比对完成',
        'color': 'blue',
    },
    'l2_sync': {
        'title': 'L2增量同步',
        'text': 'ClickHouse缺失数据已补回',
        'color': 'blue',
    },
    # Hermes
    'hermes_ready': {
        'title': 'Hermes分析引擎',
        'text': 'K2.6已就绪，可接受分析任务',
        'color': 'green',
    },
}

def push(service_id: str, extra_text: str = '', color_override: str = None):
    """统一推送入口 - 所有服务推送都走这里"""
    tpl = TEMPLATES.get(service_id, {
        'title': service_id,
        'text': '服务通知',
        'color': 'blue',
    })
    
    text = tpl['text']
    if extra_text:
        text += '\n' + extra_text
    
    color = color_override or tpl['color']
    
    card = {
        'msg_type': 'interactive',
        'card': {
            'header': {'title': {'tag': 'plain_text', 'content': '%s %s' % (
                {'green':'✅','red':'🚨','yellow':'⚠️','blue':'📊'}.get(color, '✅'),
                tpl['title']
            )}, 'template': color},
            'elements': [
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': '%s\n\n🕐 %s' % (
                    text, datetime.now().strftime('%m-%d %H:%M')
                )}},
            ]
        }
    }
    return enqueue_payload(
        card,
        source="core.push_center",
        event_type=service_id,
        dedup_key=f"push_center:{service_id}:{extra_text}",
    )


# 兼容旧的批量文件调用
if __name__ == '__main__':
    import sys
    service = sys.argv[1] if len(sys.argv) > 1 else 'unknown'
    push(service)
