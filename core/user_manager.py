import sys


#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
用户管理模块 - 根据对话用户识别身份，加载对应持仓
"""

import re
from pathlib import Path
from datetime import datetime

# 工作目录
WORKSPACE = Path(".")
HOLDINGS_DIR = WORKSPACE / "memory" / "holdings"

# 用户映射表：飞书sender_id -> 用户ID
USER_MAPPING = {
    "": {
        "user_id": "default",
        "name": "主人",
        "file": "default.md"
    },
    # 新增用户在这里添加
    # "ou_xxx": {"user_id": "user_001", "name": "张三", "file": "user_001.md"},
}


def get_user_by_sender(sender_id: str) -> dict:
    """
    根据飞书sender_id获取用户信息
    
    Args:
        sender_id: 飞书用户ID，如 ""
    
    Returns:
        dict: 用户信息，包含 user_id, name, file
    """
    user = USER_MAPPING.get(sender_id)
    if user:
        return user
    
    # 未知用户，返回默认
    return {
        "user_id": "default",
        "name": "访客",
        "file": "default.md"
    }


def load_holdings(sender_id: str = None, user_id: str = None) -> dict:
    """
    加载用户持仓数据
    
    优先从数据库读取，数据库是唯一可信数据源。
    兼容旧版文件读取（仅作为降级方案）。
    
    Args:
        sender_id: 飞书sender_id（优先）
        user_id: 用户ID（备用）
    
    Returns:
        dict: 持仓数据，包含持仓列表、历史交易等
    """
    # 优先从数据库读取（唯一可信数据源）
    try:
        from core.database import get_current_holdings
        db_holdings = get_current_holdings()
        
        if db_holdings:
            return {
                "user_id": user_id or "default",
                "name": "主人",
                "holdings": [
                    {
                        "name": h.get("name", ""),
                        "code": h.get("ts_code", ""),
                        "quantity": str(h.get("shares", 0)),
                        "cost": float(h.get("cost", 0)),
                        "stop_loss": float(h.get("stop_loss", 0)),
                        "add_position": float(h.get("add_position", 0)),
                        "reduce_position": float(h.get("reduce_position", 0)),
                    }
                    for h in db_holdings
                ],
                "history": [],
                "rules": {}
            }
    except Exception as e:
        print(f"[user_manager] 数据库读取失败，降级到文件: {e}")
    
    # 降级：从文件读取（兼容旧版）
    if sender_id:
        user = get_user_by_sender(sender_id)
        file_name = user["file"]
    elif user_id:
        file_name = f"{user_id}.md"
    else:
        file_name = "default.md"
    
    file_path = HOLDINGS_DIR / file_name
    
    if not file_path.exists():
        # 文件不存在，返回空持仓
        return {
            "user_id": user_id or "default",
            "name": "未知用户",
            "holdings": [],
            "history": [],
            "rules": {}
        }
    
    # 解析持仓文件
    return parse_holdings_file(file_path)


def parse_holdings_file(file_path: Path) -> dict:
    """
    解析持仓markdown文件
    
    Returns:
        dict: {
            "user_id": str,
            "name": str,
            "holdings": [...],
            "history": [...],
            "rules": {...}
        }
    """
    content = file_path.read_text(encoding='utf-8')
    
    result = {
        "user_id": "",
        "name": "",
        "holdings": [],
        "history": [],
        "rules": {}
    }
    
    # 提取基本信息
    user_id_match = re.search(r'- 用户ID:\s*(\S+)', content)
    name_match = re.search(r'- 名称:\s*(\S+)', content)
    
    if user_id_match:
        result["user_id"] = user_id_match.group(1)
    if name_match:
        result["name"] = name_match.group(1)
    
    # 提取当前持仓表格
    holdings_section = re.search(r'## 当前持仓\n\n(.+?)(?=\n---|\n##)', content, re.DOTALL)
    if holdings_section:
        table_content = holdings_section.group(1)
        result["holdings"] = parse_holdings_table(table_content)
    
    # 提取历史交易
    history_section = re.search(r'## 历史交易记录\n\n(.+?)(?=\n---|\n##)', content, re.DOTALL)
    if history_section:
        table_content = history_section.group(1)
        result["history"] = parse_history_table(table_content)
    
    return result


def parse_holdings_table(table_content: str) -> list:
    """解析持仓表格"""
    holdings = []
    lines = table_content.strip().split('\n')
    
    for line in lines:
        # 跳过表头和分隔线
        if line.startswith('| 股票') or line.startswith('|:---') or not line.startswith('|'):
            continue
        
        parts = [p.strip() for p in line.split('|')[1:-1]]
        if len(parts) >= 7:
            holdings.append({
                "name": parts[0],
                "code": parts[1],
                "quantity": parts[2],
                "cost": float(parts[3]) if parts[3].replace('.', '').isdigit() else 0,
                "stop_loss": float(parts[4]) if parts[4].replace('.', '').isdigit() else 0,
                "add_position": float(parts[5]) if parts[5].replace('.', '').isdigit() else 0,
                "reduce_position": float(parts[6]) if parts[6].replace('.', '').isdigit() else 0,
            })
    
    return holdings


def parse_history_table(table_content: str) -> list:
    """解析历史交易表格"""
    history = []
    lines = table_content.strip().split('\n')
    
    for line in lines:
        if line.startswith('| 日期') or line.startswith('|:---') or not line.startswith('|'):
            continue
        
        parts = [p.strip() for p in line.split('|')[1:-1]]
        if len(parts) >= 6:
            history.append({
                "date": parts[0],
                "action": parts[1],
                "name": parts[2],
                "code": parts[3],
                "price": float(parts[4]) if parts[4].replace('.', '').isdigit() else 0,
                "quantity": parts[5],
                "profit": parts[6] if len(parts) > 6 else "",
                "note": parts[7] if len(parts) > 7 else "",
            })
    
    return history


def update_holdings(sender_id: str, trade_info: dict) -> bool:
    """
    更新持仓（买入/卖出后调用）
    
    Args:
        sender_id: 飞书sender_id
        trade_info: 交易信息 {date, action, name, code, price, quantity, profit}
    
    Returns:
        bool: 是否成功
    """
    user = get_user_by_sender(sender_id)
    file_path = HOLDINGS_DIR / user["file"]
    
    # TODO: 更新持仓文件逻辑
    # 1. 读取现有持仓
    # 2. 根据交易类型更新
    # 3. 写入历史记录
    # 4. 保存文件
    
    return True


# 测试
if __name__ == "__main__":
    # 测试读取主人持仓
    sender_id = ""
    user = get_user_by_sender(sender_id)
    print(f"用户: {user['name']} ({user['user_id']})")
    
    holdings_data = load_holdings(sender_id=sender_id)
    print(f"\n持仓数量: {len(holdings_data['holdings'])}")
    for h in holdings_data['holdings']:
        print(f"  - {h['name']}({h['code']}): {h['quantity']} @ {h['cost']}")
    
    print(f"\n历史交易: {len(holdings_data['history'])} 笔")
