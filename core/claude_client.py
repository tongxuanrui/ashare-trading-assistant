"""
Claude API 客户端 — 带 prompt caching 的智能分析接口

用于 Guardian Agent 的建议质量审核、错误检测和报告生成。
"""

import os
import logging
from typing import Optional

logger = logging.getLogger("claude.client")

# 系统提示词（固定内容，适合缓存）
GUARDIAN_SYSTEM_PROMPT = """你是 OpenClaw 交易建议系统的守护者（Guardian），负责审核和分析系统产出的交易建议质量。

你的职责：
1. 分析交易建议的准确率和盈亏表现
2. 识别策略的系统性偏差和异常模式
3. 检测数据错误和逻辑漏洞
4. 生成简洁、可操作的分析报告

分析原则：
- 用数据说话，避免模糊判断
- 关注异常和偏差，正常情况简要带过
- 给出具体的改进建议，而非泛泛而谈
- 中文输出，使用 Markdown 格式
- 金额单位：万元；百分比保留1位小数

系统背景：
- OpenClaw 是一个多 Agent A股交易建议系统
- 包含 10 个选股策略：放量突破、均线多头、超跌反弹、板块龙头、主力吸筹、北向青睐、融资加仓、板块共振、连板股扩散、同板块优选
- 个股评分维度：技术面(6分)、资金面(4分)、板块(2分)、大盘(±2分)、情绪(±2分)
- 建议级别：≥8强烈推荐、5-7关注、3-4观望、≤2回避
"""


class ClaudeClient:
    """Claude API 客户端，支持 prompt caching"""

    def __init__(self, api_key: Optional[str] = None, model: str = "claude-sonnet-4-6"):
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY", "")
        self.model = model
        self._client = None

    def _get_client(self):
        if self._client is None:
            try:
                from anthropic import Anthropic
                self._client = Anthropic(api_key=self.api_key)
            except ImportError:
                raise RuntimeError("请安装 anthropic SDK: pip install anthropic")
        return self._client

    def analyze(self, user_prompt: str, system_prompt: str = None,
                max_tokens: int = 4096) -> str:
        """调用 Claude API 进行分析

        Args:
            user_prompt: 用户提示词（包含具体数据）
            system_prompt: 系统提示词（默认使用 GUARDIAN_SYSTEM_PROMPT，会被缓存）
            max_tokens: 最大输出 token 数

        Returns:
            分析结果文本
        """
        if not self.api_key:
            logger.warning("ANTHROPIC_API_KEY 未设置，跳过 Claude 分析")
            return "[Claude API 未配置，跳过智能分析]"

        system = system_prompt or GUARDIAN_SYSTEM_PROMPT

        try:
            client = self._get_client()
            response = client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=[{
                    "type": "text",
                    "text": system,
                    "cache_control": {"type": "ephemeral"},
                }],
                messages=[{"role": "user", "content": user_prompt}],
            )
            result = response.content[0].text

            # 记录 token 用量
            usage = response.usage
            logger.info(
                f"Claude API: input={usage.input_tokens} "
                f"(cached={getattr(usage, 'cache_read_input_tokens', 0)}) "
                f"output={usage.output_tokens}"
            )
            return result

        except Exception as e:
            logger.error(f"Claude API 调用失败: {e}")
            return f"[Claude API 错误: {e}]"


# 全局实例
_client = None


def get_claude_client() -> ClaudeClient:
    global _client
    if _client is None:
        _client = ClaudeClient()
    return _client
