"""
K2.6 A2A 协议 v2 — K2.6评审通过版
DeepSeek=数据层(只打包不判断) K2.6=分析层(全权决策)
"""
import json, time, re

# K2.6熔断检查
def check_circuit():
    """调用K2.6前检查熔断状态, 返回 (can_call, error_msg)"""
    try:
        from core.k26_circuit_breaker import get_k26_stats
        stats = get_k26_stats()
        if stats['is_open']:
            return (False, f"K2.6熔断中({stats['failure_count']}次连续失败)")
    except:
        pass
    return (True, None)


def record_k26_result(success: bool, error: str = ''):
    """记录K2.6调用结果(成功/失败), 用于熔断统计"""
    try:
        from core.k26_circuit_breaker import _breaker
        if not success:
            _breaker.total_calls += 1
            _breaker.failure_count += 1
            _breaker.total_failures += 1
            _breaker.last_failure_time = __import__('datetime').datetime.now()
            if _breaker.failure_count >= _breaker.max_failures:
                _breaker.is_open = True
                _breaker._alert(error, _breaker.failure_count)
        else:
            _breaker.failure_count = 0
    except:
        pass
from typing import Dict

ROUNDS = {
    1: {"name": "全景扫描", "goal": "25只全景→K2.6自己淘汰→TOP5",
        "data": ["价格","MA20偏离","L2 B/S比","L2计数","RSI","量比","换手率","涨跌幅","板块标签"],
        "output": "淘汰清单+TOP5+REQUEST", "timeout": 90,
        "rule": "DeepSeek不做任何预淘汰!25只全量投喂!"},
    2: {"name": "深度定夺+Critic", "goal": "TOP5深挖→方案×3+Critic六检",
        "data": ["MACD","布林","ATR","大单结构","情绪因子","支撑压力","同板块","新闻"],
        "output": "建仓方案×3(价位/仓位/止损/止盈)+Critic通过率+排序", "timeout": 180,
        "rule": "K2.6自己完成精选+定夺+Critic三合一"},
}

def pack_a2a(round_num: int, stock_count: int, data: Dict) -> str:
    r = ROUNDS[round_num]
    lines = [
        "[A2A v2 第{}轮] {}".format(round_num, r['name']),
        "股票数: {}只 | 数据: {}".format(stock_count, ', '.join(r['data'])),
        "要求: {}".format(r['output']),
        "铁律: {}".format(r['rule']),
    ]
    return '\n'.join(lines) + '\n' + json.dumps(data, ensure_ascii=False)[:5000]

def parse_response(resp: str) -> Dict:
    result = {"type": "ANALYZE", "content": resp, "requests": [], "done": False}
    reqs = re.findall(r'REQUEST[:\s]*([^\n\]]+)', resp, re.IGNORECASE)
    if reqs: result["type"] = "REQUEST"; result["requests"] = [r.strip() for r in reqs]
    if "【分析完成】" in resp: result["done"] = True
    if "ABORT" in resp.upper(): result["type"] = "ABORT"
    return result


def postcheck(k26_text: str, code: str = None, market_pct: float = 0) -> str:
    """
    K2.6输出后置校验 — 在K2.6分析文本后追加盘感规则检查结果
    
    Args:
        k26_text: K2.6的完整输出文本
        code: 股票代码(可从文本自动提取)
        market_pct: 大盘涨跌幅(可从rt_k获取)
        my_ma: 我预计算的MA值 {'ma5':float,'ma10':float,'ma20':float}
    Returns:
        后置校验摘要文本, 可追加到K2.6输出后面
    """
    try:
        from core.k26_postcheck import postcheck_k26_recommendation
        
        # 自动提取股票代码
        if not code:
            m = re.search(r'(\d{6})', k26_text)
            code = m.group(1) if m else '000000'
        
        # 从K2.6文本提取方向/信心/分数
        direction = 'buy'
        if re.search(r'(卖出|离场|清仓|止损触发)', k26_text):
            direction = 'sell'
        elif re.search(r'(观望|持有|不动|等待|hold)', k26_text):
            direction = 'hold'
        
        conf_match = re.search(r'信心[：:]\s*(\d+)', k26_text)
        confidence = int(conf_match.group(1)) if conf_match else 5
        
        score_match = re.search(r'(?:总分|评分|五维)[：:]\s*(\d+)', k26_text)
        score = int(score_match.group(1)) if score_match else 50
        
        # 构建市场上下文
        market_ctx = {
            'market_pct': market_pct,
            'pool_down_ratio': 0.3,  # 默认值
        }
        
        result = postcheck_k26_recommendation(
            code=code,
            k26_result={'direction': direction, 'confidence': confidence, 'score': score},
            market_ctx=market_ctx,
        )
        
        # 格式化校验结果
        lines = ['\n---', '## 🔍 盘感校验']
        
        # P0 低分熔断: score<40 → 强制否决
        if score < 40:
            lines.append('### ⛔ 低分熔断!')
            lines.append(f'- K2.6评分仅{score}/100 (<40), 不符合建仓标准')
            lines.append(f'- 原因: 技术面不贴线/板块弱/资金差')
            lines.append('> 纪律: 五维<40分自动熔断, 任何例外都不允许')
            result['vetoed'] = True
            return '\n'.join(lines)
        
        if result['vetoed']:
            lines.append('### ⛔ 建议被否决!')
            for reason in result['veto_reasons'][:3]:
                lines.append(f'- 🚫 {reason}')
            lines.append('> 以上为盘感规则自动否决,请人工复核')
        else:
            if result['score_adjust'] > 0:
                lines.append(f'### ✅ 评分上调: {result["original_score"]} → {result["adjusted_score"]} (+{result["score_adjust"]})')
            elif result['score_adjust'] < 0:
                lines.append(f'### ⚠️ 评分下调: {result["original_score"]} → {result["adjusted_score"]} ({result["score_adjust"]})')
            else:
                lines.append(f'### ✅ 评分不变: {result["original_score"]}')
            
            if result['triggered_rules']:
                lines.append(f'触发规则: {", ".join(result["triggered_rules"])}')
            if result['warnings']:
                for w in result['warnings'][:2]:
                    lines.append(f'- ⚡ {w}')
        
        # 自动记录分析日志
        try:
            from core.k26_analysis_logger import init_k26_log, log_k26_analysis
            init_k26_log()
            log_k26_analysis(code, direction, confidence, score,
                ['技术','L2','板块','情绪','宏观','产业链'] if abs(market_pct) > 0 else ['技术','L2','板块'],
                f'vetoed={result["vetoed"]} adjust={result["score_adjust"]}',
                '\n'.join(lines)[:500])
        except: pass
        
        # Hermes 最终审计
        try:
            from core.hermes_bridge import audit_k26_recommendation
            from core.l2_query import get_l2_trans
            
            # 从K2.6输出提取真实MA20偏斜
            ma20_dev = 0
            ma20_match = re.search(r'MA20.*?偏[离差][：:\s]*(-?\d+\.?\d*)%?', k26_text)
            if ma20_match:
                try: ma20_dev = float(ma20_match.group(1))
                except: pass
            
            # 从DB获取真实L2 B/S
            l2_bs = 1.0
            l2_data = get_l2_trans(code, trade_date=None)  # None=今日
            if l2_data and l2_data['count'] > 0:
                l2_bs = l2_data['bs_ratio']
            
            audit_ctx = {
                'ma20_deviation': ma20_dev,
                'l2_bs_ratio': l2_bs,
                'sector_avg_chg': market_pct if market_pct else 0
            }
            audit = audit_k26_recommendation(code,
                {'score': score, 'direction': direction, 'confidence': confidence},
                audit_ctx)
            lines.append('\n## Hermes审计')
            lines.append(f'### {audit["verdict"]}')
            for r in audit['reasons']:
                lines.append(f'- {r}')
            # 如果原本没被否决但Hermes否决了
            if not result.get('vetoed') and not audit['passed']:
                lines.append('> Hermes独立审计否决此推荐!')
        except Exception as e:
            lines.append(f'\n[Hermes审计异常: {e}]')
        
        return '\n'.join(lines)
    except Exception as e:
        return f'\n---\n[盘感校验异常: {e}]'


def check_position_risk(code: str, quantity: int, price: float) -> str:
    """建仓前仓位风控检查 — 接入 portfolio_optimizer + position_manager"""
    alerts = []
    try:
        from core.portfolio_optimizer import check_portfolio_risk
        risk = check_portfolio_risk()
        
        # 总仓位检查
        if risk.get('total_positions', 0) >= 3:
            alerts.append(f'已有{risk["total_positions"]}只持仓，再开新仓集中度偏高')
        if risk.get('max_buy_pct', 100) < 50:
            alerts.append(f'最大可买比例仅{risk["max_buy_pct"]}%，仓位受限')
        if risk.get('circuit'):
            alerts.append('组合熔断已触发，暂停开新仓!')
        
        # 单票集中度
        new_amount = quantity * price
        for alert in risk.get('alerts', []):
            alerts.append(f'风控告警: {alert}')
    except Exception:
        pass
    
    try:
        from core.stop_loss_monitor import check_stop_loss
        sl_result = check_stop_loss()
        if sl_result and sl_result.get('triggered'):
            alerts.append('有持仓已触发止损，先处理止损再开新仓!')
    except Exception:
        pass
    
    if alerts:
        return '## ⚠️ 仓位风控\n' + '\n'.join(f'- {a}' for a in alerts)
    return ''
