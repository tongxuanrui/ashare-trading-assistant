"""
推送模块
"""

from services.news.impl.pushers.feishu import FeishuPusher, ConsolePusher

__all__ = ['FeishuPusher', 'ConsolePusher']
