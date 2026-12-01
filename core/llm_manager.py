"""
LLM多模型管理器
第一阶段改造 - LLM备用
"""
import os
import time
from typing import Optional, Dict, Any
from enum import Enum

class LLMProvider(Enum):
    KIMI = "kimi"
    DEEPSEEK = "deepseek"
    TONGYI = "tongyi"

class LLMManager:
    """LLM多模型管理器 - 支持故障转移"""
    
    def __init__(self):
        self.primary = LLMProvider.KIMI
        self.current = self.primary
        self.failure_count = {provider: 0 for provider in LLMProvider}
        self.last_switch_time = None
        
        # 配置
        self.config = {
            LLMProvider.KIMI: {
                'enabled': True,
                'api_key': os.getenv('KIMI_API_KEY'),
                'timeout': 30
            },
            LLMProvider.DEEPSEEK: {
                'enabled': True,
                'api_key': os.getenv('DEEPSEEK_API_KEY'),
                'timeout': 30
            },
            LLMProvider.TONGYI: {
                'enabled': False,  # 默认关闭
                'api_key': os.getenv('TONGYI_API_KEY'),
                'timeout': 30
            }
        }
    
    def get_current_provider(self) -> LLMProvider:
        """获取当前使用的模型"""
        # 检查是否需要切回主模型
        if self.current != self.primary and self.last_switch_time:
            elapsed = time.time() - self.last_switch_time
            if elapsed > 300:  # 5分钟后尝试切回
                print('[LLMManager] 尝试切回主模型: %s' % self.primary.value)
                self.current = self.primary
        
        return self.current
    
    def report_failure(self, provider: LLMProvider, error: str = None):
        """报告模型失败"""
        self.failure_count[provider] += 1
        print('[LLMManager] %s 失败次数: %d' % (provider.value, self.failure_count[provider]))
        
        # 如果主模型失败2次，切换到备用
        if provider == self.primary and self.failure_count[provider] >= 2:
            self._failover()
    
    def report_success(self, provider: LLMProvider):
        """报告模型成功"""
        # 重置失败计数
        if self.failure_count[provider] > 0:
            print('[LLMManager] %s 恢复成功' % provider.value)
            self.failure_count[provider] = 0
    
    def _failover(self):
        """故障转移"""
        # 寻找可用的备用模型
        for provider in [LLMProvider.DEEPSEEK, LLMProvider.TONGYI]:
            if self.config[provider]['enabled'] and self.failure_count[provider] < 2:
                print('[LLMManager] 切换到备用模型: %s' % provider.value)
                self.current = provider
                self.last_switch_time = time.time()
                return
        
        print('[LLMManager] 警告: 所有备用模型均不可用')
    
    def chat(self, messages: list, **kwargs) -> Optional[str]:
        """统一的聊天接口"""
        provider = self.get_current_provider()
        
        try:
            if provider == LLMProvider.KIMI:
                from core.kimi_client import chat as kimi_chat
                response = kimi_chat(messages, **kwargs)
            elif provider == LLMProvider.DEEPSEEK:
                response = self._chat_deepseek(messages, **kwargs)
            elif provider == LLMProvider.TONGYI:
                response = self._chat_tongyi(messages, **kwargs)
            else:
                return None
            
            self.report_success(provider)
            return response
            
        except Exception as e:
            print('[LLMManager] %s 调用失败: %s' % (provider.value, str(e)[:100]))
            self.report_failure(provider, str(e))
            
            # 如果当前模型失败，尝试其他模型
            if self.current != provider:
                return None
            
            # 尝试备用模型
            self._failover()
            if self.current != provider:
                print('[LLMManager] 尝试备用模型...')
                return self.chat(messages, **kwargs)
            
            return None
    
    def _chat_backup(self, messages: list, **kwargs) -> str:
        """备用模型接口 - 预留扩展
        
        可接入的备用模型：
        - DeepSeek (deepseek-chat)
        - 通义千问 (qwen-max)
        - Claude (claude-3-haiku)
        - 其他OpenAI兼容接口
        
        接入方式：
        1. 在config/llm_multi.conf中启用并配置API Key
        2. 在此方法中实现具体调用逻辑
        3. 更新LLMProvider枚举
        """
        raise NotImplementedError(
            "备用模型暂未实现。如需接入，请：\n"
            "1. 在config/llm_multi.conf中配置模型参数\n"
            "2. 实现具体的API调用逻辑\n"
            "3. 当前仅Kimi可用"
        )

# 全局LLM管理器实例
llm_manager = LLMManager()
