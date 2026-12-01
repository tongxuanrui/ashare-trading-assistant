# -*- coding: utf-8 -*-
"""
Level-2 选股增强使用示例
展示如何在不改变现有选股策略的情况下，增加Level-2验证
"""
import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import logging
from core.stock_picker import run_stock_picking
from services.level2.stock_validator import (
    Level2StockValidator, 
    enhance_stock_picks_with_l2,
    format_l2_enhanced_picks,
    L2ValidationStatus
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def demo_basic_usage():
    """基础用法示例"""
    print("="*60)
    print("示例1: 基础用法 - 为选股结果添加Level-2验证")
    print("="*60)
    
    # 1. 执行现有选股策略（完全不变）
    picks = run_stock_picking()
    print("\n【原始选股结果】")
    for strategy, codes in picks.items():
        if codes:
            print(f"  {strategy}: {codes}")
    
    # 2. 添加Level-2验证（新增步骤）
    validator = Level2StockValidator(
        inflow_threshold=500,      # 500万净流入阈值
        big_order_threshold=100,   # 100万大单阈值
        validation_window=30       # 30分钟统计窗口
    )
    
    enhanced = enhance_stock_picks_with_l2(picks, validator)
    
    # 3. 显示增强结果
    print("\n【Level-2增强结果】")
    print(format_l2_enhanced_picks(enhanced))


def demo_filter_usage():
    """过滤用法示例"""
    print("\n" + "="*60)
    print("示例2: 过滤用法 - 只保留资金流入的股票")
    print("="*60)
    
    picks = run_stock_picking()
    validator = Level2StockValidator()
    
    print("\n【过滤前】")
    all_codes = []
    for strategy, codes in picks.items():
        all_codes.extend(codes)
    print(f"  共 {len(set(all_codes))} 只候选股")
    
    # 过滤：只保留中性及以上的股票
    filtered = {}
    for strategy, codes in picks.items():
        filtered_codes = validator.filter_by_level2(
            codes, 
            min_status=L2ValidationStatus.NEUTRAL
        )
        if filtered_codes:
            filtered[strategy] = filtered_codes
    
    print("\n【过滤后】（只保留资金流入或中性股票）")
    for strategy, codes in filtered.items():
        print(f"  {strategy}: {codes}")


def demo_recommendation():
    """推荐建议示例"""
    print("\n" + "="*60)
    print("示例3: 获取单只股票的Level-2建议")
    print("="*60)
    
    validator = Level2StockValidator()
    
    test_codes = ['002261', '002896', '600010']
    
    print("\n【个股Level-2分析】")
    for code in test_codes:
        recommendation = validator.get_recommendation(code)
        print(f"  {code}: {recommendation}")


def demo_integration_pattern():
    """整合模式示例"""
    print("\n" + "="*60)
    print("示例4: 实际整合模式")
    print("="*60)
    
    print("""
整合方式（不影响现有功能）：

方式1: 增强显示（推荐）
```python
# 原有选股
picks = run_stock_picking()

# 增加Level-2验证显示
enhanced = enhance_stock_picks_with_l2(picks)
print(format_l2_enhanced_picks(enhanced))
```

方式2: 过滤筛选
```python
picks = run_stock_picking()
validator = Level2StockValidator()

# 只保留资金流入的股票
for strategy, codes in picks.items():
    picks[strategy] = validator.filter_by_level2(
        codes, 
        min_status=L2ValidationStatus.NEUTRAL
    )
```

方式3: 实时验证
```python
validator = Level2StockValidator()

# 建仓前验证
result = validator.validate_stock('002261')
if result.status in [L2ValidationStatus.STRONG_BUY, L2ValidationStatus.BUY]:
    print("可以建仓")
else:
    print("等待更好的时机")
```
    """)


if __name__ == '__main__':
    demo_basic_usage()
    demo_filter_usage()
    demo_recommendation()
    demo_integration_pattern()
    
    print("\n" + "="*60)
    print("所有示例完成！")
    print("="*60)
