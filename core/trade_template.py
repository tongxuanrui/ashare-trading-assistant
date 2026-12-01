"""
标准交易建议模板
基于4个核心skill蒸馏
"""

TRADE_RECOMMENDATION_TEMPLATE = """
## 💡 交易建议 - {stock_name}({stock_code})

### 📊 基本信息
| 项目 | 内容 |
|:---|:---|
| **建议操作** | {action} |
| **置信度** | {confidence} |
| **分析时间** | {time} |

---

### 🎯 交易计划

**Trigger ADD（买入条件）:**
- {trigger_add}

**仓位管理:**
- 起步仓位: {starter_pct}% ({starter_amount}元)
- 最大仓位: {max_pct}% ({max_amount}元)
- 加仓步长: {add_on_step}%
- 现金缓冲: 保留5%

**Trigger REDUCE（减仓条件）:**
- 浮盈+5% → 减仓1/3，锁定利润
- 浮盈+8% → 再减仓1/3，剩余持有

**Invalidation（失效条件→必须止损）:**
- ⚠️ {invalidation}
- **一旦触发，无条件执行，不得犹豫！**

---

### ⚖️ 风险评估

| 指标 | 数值 | 说明 |
|:---|:---:|:---|
| **成功概率** | {probability}% | 基于技术和基本面判断 |
| **最大损失** | {severity}% | 跌破止损位的损失 |
| **风险等级** | {risk_level} | Low/Medium/High/Unacceptable |
| **是否可接受** | {acceptable} | ✅ 可交易 / ❌ 放弃 |

**压力测试:**
- 失效场景: {failure_scenario}
- 历史回测: {backtest_result}

---

### 📋 执行清单

- [ ] 已确认买入条件满足
- [ ] 已计算好仓位（起步{starter_pct}%）
- [ ] 已设定止损位（{stop_loss}）
- [ ] 已明确失效条件
- [ ] 风险等级可接受
- [ ] 有充足现金缓冲

---

### ⚠️ 数据缺口与风险提示

{data_gaps}

**核心风险:**
{risks}

---

### 💬 操作建议

{strategy}

---

**免责声明:** 本建议仅供参考，不构成投资建议。投资有风险，入市需谨慎。
**决策前请再次确认以上所有条件！**
"""


def format_trade_recommendation(
    stock_code: str,
    stock_name: str,
    action: str,
    confidence: str,
    entry_price: float,
    stop_loss: float,
    portfolio_value: float,
    probability: float,
    severity: float,
    risk_level: str,
    acceptable: str,
    trigger_add: str,
    invalidation: str,
    failure_scenario: str,
    backtest_result: str,
    data_gaps: str,
    risks: str,
    strategy: str,
    time: str
) -> str:
    """
    格式化交易建议
    
    Args:
        各项参数
    
    Returns:
        格式化后的建议文本
    """
    # 仓位管理常量
    MAX_SINGLE_POSITION = 0.12
    STARTER_POSITION = 0.03
    ADD_ON_STEP = 0.02
    
    # 计算仓位
    if confidence == 'high':
        starter_pct = MAX_SINGLE_POSITION
    elif confidence == 'medium':
        starter_pct = STARTER_POSITION + ADD_ON_STEP
    else:
        starter_pct = STARTER_POSITION
    
    return TRADE_RECOMMENDATION_TEMPLATE.format(
        stock_code=stock_code,
        stock_name=stock_name,
        action=action,
        confidence=confidence,
        time=time,
        trigger_add=trigger_add,
        starter_pct=f"{starter_pct*100:.0f}",
        starter_amount=f"{portfolio_value * starter_pct:.0f}",
        max_pct=f"{MAX_SINGLE_POSITION*100:.0f}",
        max_amount=f"{portfolio_value * MAX_SINGLE_POSITION:.0f}",
        add_on_step=f"{ADD_ON_STEP*100:.0f}",
        invalidation=invalidation,
        probability=f"{probability*100:.0f}",
        severity=f"{severity*100:.1f}",
        risk_level=risk_level,
        acceptable=acceptable,
        failure_scenario=failure_scenario,
        backtest_result=backtest_result,
        stop_loss=stop_loss,
        data_gaps=data_gaps,
        risks=risks,
        strategy=strategy
    )


# 测试
if __name__ == '__main__':
    print('标准建议模板测试')
    print('=' * 60)
    
    recommendation = format_trade_recommendation(
        stock_code='002261',
        stock_name='拓维信息',
        action='买入',
        confidence='medium',
        entry_price=35.50,
        stop_loss=34.50,
        portfolio_value=100000,
        probability=0.5,
        severity=0.028,
        risk_level='Medium',
        acceptable='✅ 可交易',
        trigger_add='价格突破35.50元，成交量放大',
        invalidation='价格跌破34.50元（止损-2.8%）',
        failure_scenario='大盘暴跌，AI板块集体回调',
        backtest_result='类似形态历史胜率55%，盈亏比1.5:1',
        data_gaps='缺少今日龙虎榜数据，需收盘后确认',
        risks='1. 假期不确定性 2. 板块轮动风险 3. 个股业绩风险',
        strategy='35.50买入起步仓位5%，确认上涨后加仓，严格止损34.50',
        time='2026-04-30 23:00'
    )
    
    print('Template created successfully')
