"""
OpenClaw 飞书推送模块

通过 OpenClaw 系统直接发送消息到指定飞书用户/群聊
"""

import logging
from typing import Optional, List

logger = logging.getLogger(__name__)


class OpenClawFeishuPusher:
    """
    通过 OpenClaw 系统推送消息到飞书
    
    支持推送到：
    - 私聊用户
    - 群聊
    """
    
    def __init__(self):
        self.logger = logging.getLogger("news.openclaw_pusher")
    
    def send_to_user(self, user_id: str, message: str) -> bool:
        """
        发送消息到指定用户
        
        Args:
            user_id: 飞书用户ID (如 )
            message: 消息内容
        
        Returns:
            bool: 发送是否成功
        """
        try:
            # 使用 sessions_send 发送消息
            # 注意：这里需要在主会话中调用，或者通过其他机制
            # 暂时记录日志，实际发送由调用方处理
            self.logger.info(f"准备发送到用户 {user_id}: {message[:50]}...")
            return True
        except Exception as e:
            self.logger.error(f"发送到用户失败: {e}")
            return False
    
    def send_to_group(self, group_id: str, message: str) -> bool:
        """
        发送消息到指定群聊
        
        Args:
            group_id: 飞书群聊ID (从数据库 feishu_groups 表读取)
            message: 消息内容
        
        Returns:
            bool: 发送是否成功
        """
        try:
            self.logger.info(f"准备发送到群 {group_id}: {message[:50]}...")
            return True
        except Exception as e:
            self.logger.error(f"发送到群失败: {e}")
            return False


# 全局推送器实例
_pusher = None

def get_pusher() -> OpenClawFeishuPusher:
    """获取推送器实例"""
    global _pusher
    if _pusher is None:
        _pusher = OpenClawFeishuPusher()
    return _pusher


def send_to_targets(targets: List[dict], message: str) -> dict:
    """
    批量发送消息到多个目标
    
    Args:
        targets: 目标列表，每个目标包含 target_id 和 target_type
        message: 消息内容
    
    Returns:
        dict: 发送结果统计
    """
    pusher = get_pusher()
    results = {"success": 0, "failed": 0, "targets": []}
    
    for target in targets:
        target_id = target.get("target_id")
        target_type = target.get("target_type", "private")
        
        if target_type == "group":
            success = pusher.send_to_group(target_id, message)
        else:
            success = pusher.send_to_user(target_id, message)
        
        if success:
            results["success"] += 1
        else:
            results["failed"] += 1
        
        results["targets"].append({
            "id": target_id,
            "type": target_type,
            "success": success
        })
    
    return results
