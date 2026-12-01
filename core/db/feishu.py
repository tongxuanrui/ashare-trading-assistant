"""
数据库子模块 - feishu
从 core/db/analysis.py 拆分而来
"""

import json, logging
from pathlib import Path
logger = logging.getLogger("core.db.feishu")

from core.db.connection import get_conn, _get_conn

def get_feishu_groups(active_only: bool = True) -> list:
    """从数据库获取飞书群组配置
    
    从push_channels表读取FEISHU配置，支持多群组
    """
    groups = []
    
    try:
        with get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT name, config, enabled 
                FROM push_channels 
                WHERE channel_type = 'feishu' AND enabled = 1
            """)
            
            for row in cursor.fetchall():
                try:
                    config = json.loads(row[1]) if row[1] else {}
                    
                    # 处理多群组配置
                    if 'groups' in config:
                        for group_key, group_config in config['groups'].items():
                            groups.append({
                                'group_key': group_key,
                                'name': group_key,
                                'webhook': group_config.get('webhook', ''),
                                'chat_id': group_config.get('chat_id'),
                                'push_types': group_config.get('push_types', ['alert', 'summary', 'news']),
                                'is_active': True
                            })
                    else:
                        # 单群组配置（向后兼容）
                        groups.append({
                            'group_key': 'default',
                            'name': 'default',
                            'webhook': config.get('webhook', ''),
                            'chat_id': config.get('chat_id'),
                            'push_types': config.get('push_types', ['alert', 'summary', 'news']),
                            'is_active': True
                        })
                except Exception as e:
                    logging.getLogger(__name__).warning(f"解析飞书配置失败: {e}")
                    continue
    except Exception as e:
        logging.getLogger(__name__).error(f"从push_channels读取飞书配置失败: {e}")
    
    return groups

def get_feishu_group(group_key: str) -> dict:
    """获取指定群组配置
    
    Args:
        group_key: 群组标识 (如: default, caizhaojinbao)
        
    Returns:
        dict: 群组配置，不存在返回 None
    """
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM feishu_groups WHERE group_key = ?",
            (group_key,)
        ).fetchone()
        
        if not row:
            return None
        
        group = dict(row)
        # 解析 push_types JSON
        if group.get('push_types'):
            try:
                import json
                group['push_types'] = json.loads(group['push_types'])
            except:
                group['push_types'] = []
        else:
            group['push_types'] = ['alert', 'summary', 'news']
        return group

def add_feishu_group(group_key: str, name: str, webhook: str, 
                     chat_id: str = None, push_types: list = None) -> bool:
    """添加飞书群组配置
    
    Args:
        group_key: 群组标识 (如: caizhaojinbao)
        name: 群组显示名称
        webhook: webhook URL
        chat_id: 飞书 chat_id (可选)
        push_types: 推送类型列表 (如: ['alert', 'summary', 'news'])
        
    Returns:
        bool: 是否成功
    """
    import json
    
    if push_types is None:
        push_types = ['alert', 'summary', 'news']
    
    try:
        with get_conn() as conn:
            conn.execute(
                """INSERT INTO feishu_groups 
                   (group_key, name, webhook, chat_id, push_types, is_active, updated_at)
                   VALUES (?, ?, ?, ?, ?, 1, datetime('now','localtime'))
                   ON CONFLICT(group_key) DO UPDATE SET
                       name = excluded.name,
                       webhook = excluded.webhook,
                       chat_id = excluded.chat_id,
                       push_types = excluded.push_types,
                       updated_at = datetime('now','localtime')""",
                (group_key, name, webhook, chat_id, json.dumps(push_types, ensure_ascii=False))
            )
            return True
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"add_feishu_group failed: {e}")
        return False

def update_feishu_group(group_key: str, **kwargs) -> bool:
    """更新飞书群组配置
    
    Args:
        group_key: 群组标识
        **kwargs: 要更新的字段 (name, webhook, chat_id, push_types, is_active)
        
    Returns:
        bool: 是否成功
    """
    import json
    
    allowed_fields = ['name', 'webhook', 'chat_id', 'push_types', 'is_active']
    updates = {k: v for k, v in kwargs.items() if k in allowed_fields}
    
    if not updates:
        return False
    
    # 特殊处理 push_types (JSON)
    if 'push_types' in updates and isinstance(updates['push_types'], list):
        updates['push_types'] = json.dumps(updates['push_types'], ensure_ascii=False)
    
    try:
        with get_conn() as conn:
            set_clause = ', '.join([f"{k} = ?" for k in updates.keys()])
            values = list(updates.values()) + [group_key]
            
            conn.execute(
                f"""UPDATE feishu_groups 
                    SET {set_clause}, updated_at = datetime('now','localtime')
                    WHERE group_key = ?""",
                values
            )
            return True
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"update_feishu_group failed: {e}")
        return False

def delete_feishu_group(group_key: str) -> bool:
    """删除飞书群组配置
    
    Args:
        group_key: 群组标识
        
    Returns:
        bool: 是否成功
    """
    try:
        with get_conn() as conn:
            conn.execute(
                "DELETE FROM feishu_groups WHERE group_key = ?",
                (group_key,)
            )
            return True
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"delete_feishu_group failed: {e}")
        return False

def init_feishu_groups():
    """初始化默认飞书群组配置
    
    从环境变量和配置文件读取默认配置，无硬编码
    """
    import os
    import json
    
    # 从配置文件加载（优先级最高）
    config_file = Path(__file__).parent.parent / "config" / "feishu_groups.json"
    if config_file.exists():
        try:
            with open(config_file, 'r', encoding='utf-8') as f:
                groups = json.load(f)
                for group in groups:
                    add_feishu_group(
                        group_key=group['group_key'],
                        name=group['name'],
                        webhook=group['webhook'],
                        chat_id=group.get('chat_id'),
                        push_types=group.get('push_types', ['alert', 'summary', 'news'])
                    )
            return  # 配置文件加载成功，不再从环境变量创建
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"加载飞书群组配置文件失败: {e}")
    
    # 从环境变量创建默认配置（仅当无配置文件时）
    default_webhook = os.environ.get("FEISHU_WEBHOOK")
    if default_webhook:
        add_feishu_group(
            group_key="default",
            name="私聊",
            webhook=default_webhook,
            push_types=['alert', 'summary', 'news']
        )
    
    # 招财进宝群（仅当环境变量配置时才创建）
    caizhao_webhook = os.environ.get("FEISHU_WEBHOOK_CAIZHAO")
    caizhao_chat_id = os.environ.get("FEISHU_CHAT_ID_CAIZHAO")
    if caizhao_webhook and caizhao_chat_id:
        add_feishu_group(
            group_key="caizhaojinbao",
            name="招财进宝",
            webhook=caizhao_webhook,
            chat_id=caizhao_chat_id,
            push_types=['alert', 'summary']  # 不推送新闻（避免刷屏）
        )

def get_groups_for_push(push_type: str) -> list:
    """获取需要接收指定类型推送的群组
    
    Args:
        push_type: 推送类型 (alert/summary/news)
        
    Returns:
        list: 群组配置列表
    """
    groups = get_feishu_groups(active_only=True)
    return [g for g in groups if push_type in g.get('push_types', [])]
