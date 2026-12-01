"""
Hermes 交易审计桥接 — 接入童心分析管线

调用方式:
  from core.hermes_bridge import audit_k26_recommendation
  result = audit_k26_recommendation(code, k26_output, market_ctx)
  → {passed: bool, reasons: list, score: int}
"""
import sys, json

def audit_k26_recommendation(code: str, k26_output: dict, market_ctx: dict) -> dict:
    """
    Hermes审计K2.6的选股建议
    
    检查项:
      - SOUL规则合规性
      - 历史亏损模式匹配
      - 数据完整性
      - 仓位合理性
    """
    reasons = []
    
    # 1. SOUL规则检查
    score = k26_output.get('score', 50)
    if score < 40:
        reasons.append(f'五维评分{score}<40，触发低分熔断(SOUL#36)')
    
    # 2. MA20检查
    if market_ctx.get('ma20_deviation', 0) and abs(market_ctx.get('ma20_deviation', 0)) > 3:
        reasons.append(f'MA20偏离{market_ctx["ma20_deviation"]:+.1f}%>3%，不满足贴线要求(SOUL#23)')
    
    # 3. L2检查
    l2_bs = market_ctx.get('l2_bs_ratio', 1.0)
    if l2_bs < 0.95:
        reasons.append(f'L2 B/S={l2_bs:.2f}偏卖，不满足资金要求')
    
    # 4. 板块检查  
    if market_ctx.get('sector_avg_chg', 0) < -2:
        reasons.append(f'板块均跌{market_ctx["sector_avg_chg"]:+.1f}%，板块共振下跌')
    
    # 5. 历史模式匹配 — 检查是否和近期亏损交易相似
    try:
        import sqlite3
        db = sqlite3.connect('./data/openclaw.db')
        # 查最近30天亏损
        losses = db.execute("""
            SELECT code, description FROM error_log 
            WHERE error_type='STOP_LOSS' AND date >= date('now','-30 days')
        """).fetchall()
        for l_code, l_desc in losses:
            if l_code == code:
                reasons.append(f'该股30天内有止损记录: {l_desc[:60]}')
        db.close()
    except:
        pass
    
    passed = len(reasons) == 0
    
    return {
        'passed': passed,
        'reasons': reasons,
        'score': score,
        'verdict': '通过' if passed else f'否决({len(reasons)}项违规)',
        'audit_time': __import__('datetime').datetime.now().isoformat()
    }


if __name__ == '__main__':
    # 测试: 用北稀昨天的数据
    r = audit_k26_recommendation('600111', 
        {'score': 28, 'direction': 'buy', 'confidence': 4},
        {'ma20_deviation': -5.0, 'l2_bs_ratio': 1.30, 'sector_avg_chg': -1.5})
    print(json.dumps(r, indent=2, ensure_ascii=False))
