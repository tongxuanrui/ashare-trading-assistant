#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
飞书通知通用模块
所有服务统一使用此模块发送飞书消息
"""

import logging
import requests
from core.notification_gateway import enqueue_post, enqueue_text, is_managed_webhook

logger = logging.getLogger(__name__)

class FeishuNotifier:
    """兼容通知器：只入统一队列，不直接访问飞书。"""
    
    def __init__(self, webhook_url: str = None):
        """
        初始化
        
        Args:
            webhook_url: 飞书机器人 webhook 地址，默认使用配置值
        """
        self.source = "utils.feishu_notifier"
        self.webhook_url = webhook_url
        self.use_gateway = webhook_url is None or is_managed_webhook(webhook_url)
    
    def send_alert(self, message: str, title: str = "🔔 系统通知", 
                   retries: int = 3, retry_delay: int = 1) -> bool:
        """
        发送告警消息
        
        Args:
            message: 消息内容
            title: 消息标题
            retries: 重试次数
            retry_delay: 重试间隔（秒，指数退避）
        
        Returns:
            bool: 是否发送成功
        """
        if self.use_gateway:
            queued = enqueue_post(
                title,
                message,
                source=self.source,
                event_type="alert",
                severity="warning",
            )
            logger.info("notification queued=%s title=%s", queued, title)
            return queued
        payload = {
            "msg_type": "post",
            "content": {"post": {"zh_cn": {"title": title, "content": [[{"tag": "text", "text": message}]]}}},
        }
        for attempt in range(retries):
            try:
                response = requests.post(self.webhook_url, json=payload, timeout=10)
                if response.status_code == 200 and response.json().get("code") == 0:
                    return True
            except Exception as exc:
                logger.error("non-managed Feishu alert attempt %s failed: %s", attempt + 1, exc)
            if attempt < retries - 1:
                import time
                time.sleep(retry_delay * (2 ** attempt))
        return False
    
    def send_simple_text(self, text: str) -> bool:
        """
        发送简单文本消息
        
        Args:
            text: 纯文本内容
        """
        if self.use_gateway:
            return enqueue_text(text, source=self.source, event_type="text")
        try:
            return requests.post(
                self.webhook_url,
                json={"msg_type": "text", "content": {"text": text}},
                timeout=10,
            ).status_code == 200
        except Exception as exc:
            logger.error("non-managed Feishu text failed: %s", exc)
            return False


# 全局实例（单例模式）
_default_notifier = None

def get_notifier() -> FeishuNotifier:
    """获取默认通知器实例"""
    global _default_notifier
    if _default_notifier is None:
        _default_notifier = FeishuNotifier()
    return _default_notifier


def send_alert(message: str, title: str = "🔔 系统通知") -> bool:
    """
    快捷函数：发送告警
    
    使用示例：
        from utils.feishu_notifier import send_alert
        send_alert("新闻采集失败", title="🚨 新闻告警")
    """
    return get_notifier().send_alert(message, title)


def send_simple_text(text: str) -> bool:
    """快捷函数：发送简单文本"""
    return get_notifier().send_simple_text(text)


if __name__ == '__main__':
    # 测试
    notifier = FeishuNotifier()
    notifier.send_alert("测试消息\n这是第二行", title="🧪 飞书通知测试")
