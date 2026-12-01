# -*- coding: utf-8 -*-
"""
feishu_portfolio_handler.py — 飞书持仓截图自动处理

功能：
- 接收飞书图片消息
- OCR识别持仓信息
- 自动同步到数据库
- 返回格式化结果
"""

import os
import sys
import logging
from typing import Dict, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.position_manager import sync_portfolio_from_ocr, format_sync_result

logger = logging.getLogger(__name__)


def handle_portfolio_screenshot(image_path: str, owner: str = 'default') -> Dict:
    """处理持仓截图

    Args:
        image_path: 图片文件路径
        owner: 用户标识 (aunt/master)

    Returns:
        处理结果
    """
    try:
        # 1. OCR识别（这里需要接入实际的OCR服务）
        # 暂时使用模拟数据，实际应该调用OCR API
        ocr_text = _mock_ocr_recognize(image_path)

        if not ocr_text:
            return {
                'success': False,
                'error': 'OCR识别失败，无法提取文本',
                'message': '请确保截图清晰，包含股票代码、名称、成本价和持仓数量'
            }

        # 2. 同步持仓
        result = sync_portfolio_from_ocr(ocr_text, owner)

        # 3. 格式化返回
        return {
            'success': True,
            'message': format_sync_result(result),
            'raw_result': result
        }

    except Exception as e:
        logger.error(f"处理持仓截图失败: {e}")
        return {
            'success': False,
            'error': str(e),
            'message': f'处理失败: {str(e)}'
        }


def _mock_ocr_recognize(image_path: str) -> Optional[str]:
    """模拟OCR识别（实际应该调用OCR API）

    实际集成时，这里应该调用：
    - 百度OCR API
    - 腾讯OCR API
    - 或其他OCR服务
    """
    # TODO: 接入实际OCR服务
    # 目前返回None，表示需要手动提供OCR文本
    return None


def handle_portfolio_text(text: str, owner: str = 'default') -> Dict:
    """处理OCR文本（用户直接粘贴OCR结果）

    Args:
        text: OCR识别的文本
        owner: 用户标识

    Returns:
        处理结果
    """
    try:
        result = sync_portfolio_from_ocr(text, owner)

        return {
            'success': True,
            'message': format_sync_result(result),
            'raw_result': result
        }

    except Exception as e:
        logger.error(f"处理持仓文本失败: {e}")
        return {
            'success': False,
            'error': str(e),
            'message': f'处理失败: {str(e)}'
        }


# ═══════════════════════════════════════════════════════════════
# 飞书消息格式
# ═══════════════════════════════════════════════════════════════

def create_portfolio_sync_card(result: Dict) -> Dict:
    """创建飞书卡片消息"""
    if not result.get('success'):
        return {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": "持仓同步失败"},
                "template": "red"
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {"tag": "plain_text", "content": result.get('message', '未知错误')}
                }
            ]
        }

    # 成功卡片
    raw = result.get('raw_result', {})
    summary = raw.get('summary', {})
    changes = raw.get('changes', {})

    elements = []

    # 统计
    total = sum(summary.values())
    elements.append({
        "tag": "div",
        "text": {"tag": "lark_md", "content": f"**共处理 {total} 只股票**"}
    })

    # 变更详情
    for change_type, items in changes.items():
        if not items:
            continue

        emoji_map = {
            'added': '+ 新增',
            'increased': '▲ 加仓',
            'decreased': '▼ 减仓',
            'cost_changed': '~ 成本变化',
            'closed': '× 清仓',
            'unchanged': '= 无变化'
        }

        title = emoji_map.get(change_type, change_type)
        content = f"**{title}** ({len(items)}只)\n"
        for item in items[:5]:  # 最多显示5条
            content += f"• {item}\n"
        if len(items) > 5:
            content += f"... 还有 {len(items) - 5} 只\n"

        elements.append({
            "tag": "div",
            "text": {"tag": "lark_md", "content": content}
        })

    # 时间
    elements.append({
        "tag": "div",
        "text": {"tag": "plain_text", "content": f"同步时间: {raw.get('timestamp', '')}"}
    })

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": "持仓同步完成"},
            "template": "green"
        },
        "elements": elements
    }


# ═══════════════════════════════════════════════════════════════
# 便捷函数
# ═══════════════════════════════════════════════════════════════

def quick_sync_portfolio(text: str, owner: str = 'default') -> str:
    """快速同步持仓并返回文本结果

    用于飞书机器人直接回复
    """
    result = handle_portfolio_text(text, owner)

    if result['success']:
        return result['message']
    else:
        return f"同步失败: {result.get('error', '未知错误')}"
