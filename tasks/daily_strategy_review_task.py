#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
策略进化定时任务
收盘后自动运行，生成策略复盘报告
"""

import sys
sys.path.insert(0, '.')

from datetime import datetime
from agents.daily_strategy_review import run_daily_review

def main():
    """主函数"""
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 开始每日策略复盘...")
    
    try:
        report = run_daily_review()
        print("[OK] 策略复盘完成，报告已推送")
        return 0
    except Exception as e:
        print(f"[ERROR] 策略复盘失败: {e}")
        import traceback
        traceback.print_exc()
        return 1

if __name__ == '__main__':
    exit(main())
