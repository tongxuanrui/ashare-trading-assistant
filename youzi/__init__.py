# -*- coding: utf-8 -*-
"""
youzi —— 游资战法子系统

定位：用游资的认知框架（情绪周期 / 龙头卡位 / 接力博弈 / 龙虎榜 / 纪律红线）
      做一个比 99% 散户跟随者更冷静的"纪律型猎物"。
      不追求"成为游资"（资金+速度散户拿不到），追求"偷游资的脑子"。

铁律：
  1. 完全独立于受保护的 core\ —— 只单向 import core 读数据/工具，绝不改 core。
  2. 自己的 youzi.db，绝不写主库（主库只读）。
  3. 影子模式默认开 —— 只记录"会怎么做"，验证够样本前绝不实盘、绝不推交易信号。

阶段：Phase 0 骨架（当前）→ 1 盘面 → 2 模型 → 3 影子≥1月 → 4 灰度告警
"""
import os, sys

# 确保 workspace 在 sys.path，使 `from youzi.x import y` 可用
_WS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WS not in sys.path:
    sys.path.insert(0, _WS)

__version__ = '0.1.0-phase0'
