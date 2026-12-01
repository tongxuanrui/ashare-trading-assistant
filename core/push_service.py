#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
推送服务 - 统一推送管理器

支持多渠道：飞书、企业微信、微信、邮件等
插件化架构，易于扩展
"""

import sys
sys.path.insert(0, '.')

import logging
import json
from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Any, Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from core.database import get_conn

logger = logging.getLogger("push.service")


class ChannelType(Enum):
    """推送渠道类型"""
    FEISHU = "feishu"           # 飞书
    WECHAT_WORK = "wechat_work" # 企业微信
    WECHAT = "wechat"           # 微信（个人号）
    EMAIL = "email"             # 邮件
    SMS = "sms"                 # 短信
    WEBHOOK = "webhook"         # 通用Webhook


class MessageType(Enum):
    """消息类型"""
    TEXT = "text"
    MARKDOWN = "markdown"
    NEWS = "news"               # 新闻卡片
    ALERT = "alert"             # 告警
    REPORT = "report"           # 报告


@dataclass
class Message:
    """统一消息格式"""
    content: str
    msg_type: MessageType = MessageType.TEXT
    title: Optional[str] = None
    channel: Optional[ChannelType] = None  # None=所有渠道
    priority: int = 0           # 优先级（越大越优先）
    metadata: Dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=datetime.now)
    
    def to_dict(self) -> dict:
        return {
            'content': self.content,
            'msg_type': self.msg_type.value,
            'title': self.title,
            'channel': self.channel.value if self.channel else None,
            'priority': self.priority,
            'metadata': self.metadata,
            'timestamp': self.timestamp.isoformat(),
        }


class PushChannel(ABC):
    """
    推送渠道抽象基类
    
    所有推送渠道必须继承此类
    """
    
    def __init__(self, name: str, channel_type: ChannelType, config: dict = None):
        self.name = name
        self.channel_type = channel_type
        self.config = config or {}
        self.enabled = True
        self._last_error = None
    
    @abstractmethod
    def send(self, message: Message) -> bool:
        """
        发送消息
        
        Args:
            message: 消息对象
            
        Returns:
            是否成功
        """
        pass
    
    @abstractmethod
    def check_health(self) -> bool:
        """检查渠道健康状态"""
        pass
    
    def format_message(self, message: Message) -> Any:
        """
        格式化消息为渠道特定格式
        子类可重写
        """
        return message.content
    
    def enable(self):
        self.enabled = True
    
    def disable(self):
        self.enabled = False


class FeishuChannel(PushChannel):
    """飞书推送渠道"""
    
    def __init__(self, config: dict = None):
        super().__init__("飞书", ChannelType.FEISHU, config)
        self.webhook = config.get('webhook') if config else None
    
    def send(self, message: Message) -> bool:
        if not self.webhook:
            logger.error("Feishu webhook not configured")
            return False
        
        try:
            import requests
            from core.notification_gateway import enqueue_payload, is_managed_webhook
            payload = self.format_message(message)
            if is_managed_webhook(self.webhook):
                return enqueue_payload(
                    payload,
                    source="core.push_service",
                    event_type=message.msg_type.value,
                    metadata={"message_id": message.id},
                )
            
            resp = requests.post(
                self.webhook,
                json=payload,
                timeout=10
            )
            
            if resp.status_code == 200:
                result = resp.json()
                if result.get('code') == 0:
                    logger.info(f"Feishu message sent: {message.title or 'no title'}")
                    return True
                else:
                    logger.error(f"Feishu API error: {result}")
                    return False
            else:
                logger.error(f"Feishu HTTP error: {resp.status_code}")
                return False
                
        except Exception as e:
            logger.error(f"Feishu send failed: {e}")
            self._last_error = str(e)
            return False
    
    def format_message(self, message: Message) -> dict:
        """格式化为飞书消息格式"""
        if message.msg_type == MessageType.MARKDOWN:
            return {
                "msg_type": "interactive",
                "card": {
                    "header": {
                        "title": {"tag": "plain_text", "content": message.title or "消息"},
                    },
                    "elements": [
                        {"tag": "div", "text": {"tag": "lark_md", "content": message.content}}
                    ]
                }
            }
        else:
            return {
                "msg_type": "text",
                "content": {"text": message.content}
            }
    
    def check_health(self) -> bool:
        return self.webhook is not None and len(self.webhook) > 0


class WechatChannel(PushChannel):
    """微信个人号推送渠道 - 通过 OpenClaw 微信插件发送"""
    
    def __init__(self, config: dict = None):
        super().__init__("微信", ChannelType.WECHAT, config)
        self.user_id = config.get('user_id') if config else None
        self._openclaw_weixin = None
    
    def _get_weixin_plugin(self):
        """获取 OpenClaw 微信插件实例"""
        if self._openclaw_weixin is not None:
            return self._openclaw_weixin
        
        try:
            # 尝试从 OpenClaw 运行时获取微信插件
            # 注意：这里假设 OpenClaw 微信插件提供了发送接口
            import sys
            sys.path.insert(0, './var/user　Ｊ　Ｃ　Ｄ/.openclaw/extensions/openclaw-weixin')
            
            # 尝试导入微信插件模块
            try:
                from openclaw_weixin import WeixinClient
                self._openclaw_weixin = WeixinClient()
                return self._openclaw_weixin
            except ImportError:
                pass
            
            # 备选：通过 OpenClaw 内部接口发送
            # 这需要 OpenClaw 提供发送消息的 API
            self._openclaw_weixin = 'openclaw_internal'
            return self._openclaw_weixin
            
        except Exception as e:
            logger.error(f"Failed to init Wechat plugin: {e}")
            return None
    
    def send(self, message: Message) -> bool:
        """发送消息到微信"""
        plugin = self._get_weixin_plugin()
        if not plugin:
            logger.error("Wechat plugin not available")
            return False
        
        try:
            # 格式化消息
            text = self._format_text(message)
            
            if plugin == 'openclaw_internal':
                # 通过 OpenClaw 内部机制发送
                # 这需要 OpenClaw 提供发送接口
                return self._send_via_openclaw(text)
            else:
                # 直接调用插件发送
                return plugin.send_message(text)
                
        except Exception as e:
            logger.error(f"Wechat send failed: {e}")
            self._last_error = str(e)
            return False
    
    def _format_text(self, message: Message) -> str:
        """格式化为微信文本"""
        if message.title:
            return f"{message.title}\n\n{message.content}"
        return message.content
    
    def _send_via_openclaw(self, text: str) -> bool:
        """通过 OpenClaw 内部接口发送"""
        # 这里需要 OpenClaw 提供发送消息的 API
        # 暂时返回 False，等待 OpenClaw 接口
        logger.warning("OpenClaw internal send not implemented yet")
        return False
    
    def check_health(self) -> bool:
        """检查微信渠道健康状态"""
        plugin = self._get_weixin_plugin()
        return plugin is not None


class WechatWorkChannel(PushChannel):
    """企业微信推送渠道"""
    
    def __init__(self, config: dict = None):
        super().__init__("企业微信", ChannelType.WECHAT_WORK, config)
        self.webhook = config.get('webhook') if config else None
    
    def send(self, message: Message) -> bool:
        if not self.webhook:
            logger.error("WechatWork webhook not configured")
            return False
        
        try:
            import requests
            
            payload = self.format_message(message)
            
            resp = requests.post(
                self.webhook,
                json=payload,
                timeout=10
            )
            
            if resp.status_code == 200:
                result = resp.json()
                if result.get('errcode') == 0:
                    logger.info(f"WechatWork message sent: {message.title or 'no title'}")
                    return True
                else:
                    logger.error(f"WechatWork API error: {result}")
                    return False
            else:
                logger.error(f"WechatWork HTTP error: {resp.status_code}")
                return False
                
        except Exception as e:
            logger.error(f"WechatWork send failed: {e}")
            self._last_error = str(e)
            return False
    
    def format_message(self, message: Message) -> dict:
        """格式化为企业微信消息格式"""
        if message.msg_type == MessageType.MARKDOWN:
            return {
                "msgtype": "markdown",
                "markdown": {"content": f"**{message.title}**\n\n{message.content}"}
            }
        else:
            return {
                "msgtype": "text",
                "text": {"content": message.content}
            }
    
    def check_health(self) -> bool:
        return self.webhook is not None and len(self.webhook) > 0


class PushManager:
    """
    统一推送管理器
    
    管理所有推送渠道，提供统一发送接口
    """
    
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        self.channels: Dict[ChannelType, PushChannel] = {}
        self.default_channel: Optional[ChannelType] = None
        self._initialized = True
        
        self._ensure_tables()
        self._load_config()
    
    def _ensure_tables(self):
        """确保数据库表存在"""
        with get_conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS push_channels (
                    channel_type TEXT PRIMARY KEY,
                    name TEXT,
                    config TEXT,  -- JSON
                    enabled INTEGER DEFAULT 1,
                    is_default INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT (datetime('now','localtime')),
                    updated_at TEXT DEFAULT (datetime('now','localtime'))
                );
                
                CREATE TABLE IF NOT EXISTS push_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_type TEXT,
                    msg_type TEXT,
                    title TEXT,
                    content_preview TEXT,
                    success INTEGER,
                    error TEXT,
                    sent_at TEXT DEFAULT (datetime('now','localtime'))
                );
                
                CREATE INDEX IF NOT EXISTS idx_push_history_time 
                    ON push_history(sent_at);
            """)
    
    def _load_config(self):
        """从数据库加载配置"""
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT channel_type, config, enabled, is_default FROM push_channels WHERE enabled=1"
            ).fetchall()
        
        for row in rows:
            channel_type = ChannelType(row[0])
            config = json.loads(row[1]) if row[1] else {}
            is_default = row[3]
            
            self._init_channel(channel_type, config)
            
            if is_default:
                self.default_channel = channel_type
        
        # 如果没有配置，尝试从环境变量初始化飞书
        if not self.channels:
            self._init_from_env()
    
    def _init_channel(self, channel_type: ChannelType, config: dict):
        """初始化单个渠道"""
        if channel_type == ChannelType.FEISHU:
            channel = FeishuChannel(config)
        elif channel_type == ChannelType.WECHAT:
            channel = WechatChannel(config)
        elif channel_type == ChannelType.WECHAT_WORK:
            channel = WechatWorkChannel(config)
        else:
            logger.warning(f"Unknown channel type: {channel_type}")
            return
        
        self.channels[channel_type] = channel
        logger.info(f"Initialized push channel: {channel.name}")
    
    def _init_from_env(self):
        """从环境变量初始化"""
        import os
        
        # 飞书
        feishu_webhook = os.getenv('FEISHU_WEBHOOK')
        if feishu_webhook:
            self.register_channel(
                ChannelType.FEISHU,
                {"webhook": feishu_webhook},
                is_default=True
            )
        
        # 企业微信
        wx_webhook = os.getenv('WECHAT_WORK_WEBHOOK')
        if wx_webhook:
            self.register_channel(
                ChannelType.WECHAT_WORK,
                {"webhook": wx_webhook}
            )
    
    def register_channel(self, channel_type: ChannelType, config: dict, 
                         is_default: bool = False) -> PushChannel:
        """
        注册推送渠道
        
        Args:
            channel_type: 渠道类型
            config: 配置字典
            is_default: 是否设为默认
        """
        self._init_channel(channel_type, config)
        
        if is_default:
            self.default_channel = channel_type
        
        # 持久化到数据库
        with get_conn() as conn:
            # 清除其他默认
            if is_default:
                conn.execute("UPDATE push_channels SET is_default=0")
            
            conn.execute(
                """INSERT OR REPLACE INTO push_channels 
                   (channel_type, name, config, enabled, is_default, updated_at)
                   VALUES (?, ?, ?, 1, ?, datetime('now','localtime'))""",
                (channel_type.value, channel_type.name, json.dumps(config), 
                 1 if is_default else 0)
            )
        
        return self.channels[channel_type]
    
    def send(self, message: Message, 
             channels: List[ChannelType] = None,
             fallback: bool = True) -> Dict[ChannelType, bool]:
        """
        发送消息
        
        Args:
            message: 消息对象
            channels: 指定渠道（None=所有启用渠道或消息指定的渠道）
            fallback: 失败时是否尝试其他渠道
            
        Returns:
            {channel_type: success}
        """
        # 确定目标渠道
        if channels is None:
            if message.channel:
                channels = [message.channel]
            else:
                channels = list(self.channels.keys())
        
        results = {}
        any_success = False
        
        for channel_type in channels:
            if channel_type not in self.channels:
                logger.warning(f"Channel not found: {channel_type}")
                results[channel_type] = False
                continue
            
            channel = self.channels[channel_type]
            
            if not channel.enabled:
                logger.debug(f"Channel disabled: {channel_type}")
                results[channel_type] = False
                continue
            
            # 发送
            success = channel.send(message)
            results[channel_type] = success
            
            if success:
                any_success = True
            
            # 记录历史
            self._record_history(channel_type, message, success)
        
        # 失败回退
        if not any_success and fallback and self.default_channel:
            if self.default_channel not in channels:
                logger.info(f"Fallback to default channel: {self.default_channel}")
                success = self.channels[self.default_channel].send(message)
                results[self.default_channel] = success
                self._record_history(self.default_channel, message, success)
        
        return results
    
    def _record_history(self, channel_type: ChannelType, message: Message, success: bool):
        """记录发送历史"""
        with get_conn() as conn:
            conn.execute(
                """INSERT INTO push_history 
                   (channel_type, msg_type, title, content_preview, success)
                   VALUES (?, ?, ?, ?, ?)""",
                (channel_type.value, message.msg_type.value, 
                 message.title, message.content[:100], 1 if success else 0)
            )
    
    def send_text(self, content: str, title: str = None, 
                  channel: ChannelType = None) -> Dict[ChannelType, bool]:
        """便捷方法：发送文本"""
        msg = Message(
            content=content,
            msg_type=MessageType.TEXT,
            title=title,
            channel=channel
        )
        return self.send(msg)
    
    def send_markdown(self, content: str, title: str = None,
                      channel: ChannelType = None) -> Dict[ChannelType, bool]:
        """便捷方法：发送Markdown"""
        msg = Message(
            content=content,
            msg_type=MessageType.MARKDOWN,
            title=title,
            channel=channel
        )
        return self.send(msg)
    
    def send_news(self, title: str, content: str, source: str = None,
                  channel: ChannelType = None) -> Dict[ChannelType, bool]:
        """便捷方法：发送新闻"""
        msg = Message(
            content=content,
            msg_type=MessageType.NEWS,
            title=title,
            channel=channel,
            metadata={'source': source}
        )
        return self.send(msg)
    
    def get_channels_status(self) -> Dict[str, dict]:
        """获取所有渠道状态"""
        return {
            ch.name: {
                'type': ch.channel_type.value,
                'enabled': ch.enabled,
                'healthy': ch.check_health(),
                'last_error': ch._last_error,
            }
            for ch in self.channels.values()
        }
    
    def get_history(self, limit: int = 20) -> List[dict]:
        """获取发送历史"""
        with get_conn() as conn:
            rows = conn.execute(
                """SELECT channel_type, msg_type, title, success, sent_at
                   FROM push_history
                   ORDER BY sent_at DESC LIMIT ?""",
                (limit,)
            ).fetchall()
        
        return [
            {
                'channel': row[0],
                'type': row[1],
                'title': row[2],
                'success': bool(row[3]),
                'time': row[4],
            }
            for row in rows
        ]


# 全局实例
_manager = None

def get_push_manager() -> PushManager:
    """获取推送管理器单例"""
    global _manager
    if _manager is None:
        _manager = PushManager()
    return _manager


# 便捷函数
def send_message(content: str, title: str = None, 
                 msg_type: MessageType = MessageType.TEXT,
                 channel: ChannelType = None) -> Dict[ChannelType, bool]:
    """发送消息"""
    msg = Message(content=content, msg_type=msg_type, title=title, channel=channel)
    return get_push_manager().send(msg)

def send_text(content: str, title: str = None, channel: ChannelType = None):
    """发送文本"""
    return get_push_manager().send_text(content, title, channel)

def send_markdown(content: str, title: str = None, channel: ChannelType = None):
    """发送Markdown"""
    return get_push_manager().send_markdown(content, title, channel)

def send_news(title: str, content: str, source: str = None, channel: ChannelType = None):
    """发送新闻"""
    return get_push_manager().send_news(title, content, source, channel)


if __name__ == '__main__':
    # 测试
    print("Push Service Test")
    print("=================")
    
    manager = get_push_manager()
    
    print("\nChannels status:")
    for name, status in manager.get_channels_status().items():
        print(f"  {name}: enabled={status['enabled']}, healthy={status['healthy']}")
    
    # 发送测试消息
    # result = send_text("测试消息", "测试标题")
    # print(f"\nSend result: {result}")
    
    print("\nHistory:")
    for h in manager.get_history(limit=5):
        print(f"  [{h['time']}] {h['channel']}: {h['title']} ({'OK' if h['success'] else 'FAIL'})")
