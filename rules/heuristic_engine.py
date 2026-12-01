"""
盘感规则引擎 — heuristics.yaml 的运行时

职责:
  1. 加载 rules/heuristics.yaml
  2. 根据传入的 context dict 评估每条规则
  3. 返回: 否决列表 / 加减分 / 告警列表
  4. 供 K2.6 后置校验 + 实时推送使用

context 字段约定 (由调用方注入):
  # 市场
  market_pct         float  上证涨跌幅%
  pool_down_ratio    float  池内下跌占比(0-1)
  down_limit_count   int    跌停家数
  up_limit_count     int    涨停家数
  index_below_ma20   bool   上证在MA20下方
  sh_index_pct       float  同market_pct (兼容)
  
  # 板块
  sector_phase       str    '主升期'/'启动期'/'退潮期'/'高潮期'
  sector_score       float  板块热度评分
  sector_heat        float  同sector_score
  sector_pct         float  板块涨跌幅%
  sector_down_count  int    同板块下跌个数
  sector_name        str    板块名
  
  # 个股
  stock_chg          float  个股涨跌幅%
  price              float  现价
  ma20               float  MA20值
  ma20_deviation     float  (price-ma20)/ma20
  vol_ratio          float  量比
  turnover           float  换手率%
  avg_amplitude_5d   float  近5日平均振幅%
  prev_day_chg       float  昨日涨幅%
  
  # L2
  l2_bs_ratio        float  L2 买卖比
  l2_net_flow        float  L2净流入(归一化)
  order_buy_ratio    float  委托买卖比
  trans_buy_ratio    float  成交买卖比
  big_order_net      float  大单净额(万)
  l2_total_count     int    L2总笔数
  
  # 持仓/风控
  is_holding         bool   是否持仓
  position_pct       float  仓位占比%
  total_position_pct float  总仓位%
  consecutive_losses int    连亏笔数
  weekly_loss_pct    float  本周亏损%
  
  # 五维/K2.6
  five_dim           float  五维总分(100分制)
  five_dim_total     float  同five_dim (兼容旧字段名)
  k26_confidence     float  K2.6信心分(1-10)
  data_integrity     float  数据完整性%(0-100)
  
  # 时间
  hour               int    当前小时
  minute             int    当前分钟
  weekday            int    0=周一...4=周五
  day_of_month       int    几号
  
  # 涨跌停
  limit_up_open_count int   涨停打开次数
  is_limit_up         bool  是否涨停
"""
import os
import yaml
import logging
from typing import Dict, List, Any, Tuple
from datetime import datetime

logger = logging.getLogger(__name__)

RULES_PATH = os.path.join(os.path.dirname(__file__), 'heuristics.yaml')

# ── 规则缓存 ──
_rules_cache = None
_rules_mtime = 0


def _load_rules() -> List[Dict]:
    """加载规则文件（带文件修改时间缓存）"""
    global _rules_cache, _rules_mtime
    try:
        mtime = os.path.getmtime(RULES_PATH)
        if _rules_cache is not None and mtime == _rules_mtime:
            return _rules_cache
        with open(RULES_PATH, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
        _rules_cache = data.get('rules', [])
        _rules_mtime = mtime
        return _rules_cache
    except Exception as e:
        logger.error(f"加载heuristics.yaml失败: {e}")
        return []


def _eval_trigger(trigger_expr: str, ctx: Dict) -> bool:
    """
    安全评估触发条件表达式
    
    支持的运算符: >, <, >=, <=, ==, !=, AND, OR, NOT, IN
    变量来自 ctx dict
    """
    if not trigger_expr:
        return False
    
    # 归一化: 统一大小写关键字
    expr = trigger_expr
    expr = expr.replace(' AND ', ' and ')
    expr = expr.replace(' OR ', ' or ')
    expr = expr.replace(' NOT ', ' not ')
    expr = expr.replace(' IN ', ' in ')
    
    try:
        # 安全评估: 只允许比较/逻辑运算
        # 注入 ctx 变量 + 安全的内建函数
        safe_builtins = {'abs': abs, 'min': min, 'max': max, 'True': True, 'False': False}
        eval_ns = {**safe_builtins, **ctx}
        result = eval(expr, {"__builtins__": {}}, eval_ns)
        return bool(result)
    except Exception as e:
        # 条件评估失败 → 不触发（安全侧）
        logger.debug(f"规则触发条件评估失败: {trigger_expr} → {e}")
        return False


class HeuristicResult:
    """规则引擎输出"""
    
    def __init__(self):
        self.vetoes: List[Dict] = []       # 否决列表
        self.warnings: List[Dict] = []     # 告警列表
        self.score_adjust: int = 0         # 总分调整
        self.boosts: List[Dict] = []       # 加分明细
        self.reduces: List[Dict] = []      # 减分明细
        self.triggered_rules: List[str] = []  # 触发的规则ID
    
    @property
    def is_vetoed(self) -> bool:
        """是否有否决规则触发"""
        return len(self.vetoes) > 0
    
    @property
    def adjusted_score(self) -> int:
        """总调整分"""
        return self.score_adjust
    
    def to_dict(self) -> Dict:
        return {
            'vetoed': self.is_vetoed,
            'veto_reasons': [v['reason'] for v in self.vetoes],
            'warnings': [w['reason'] for w in self.warnings],
            'score_adjust': self.score_adjust,
            'boosts': self.boosts,
            'reduces': self.reduces,
            'triggered_rules': self.triggered_rules,
        }
    
    def format_for_push(self) -> str:
        """格式化为飞书推送文本"""
        lines = []
        if self.vetoes:
            lines.append("🚫 否决:")
            for v in self.vetoes:
                lines.append(f"  [{v['id']}] {v['reason']}")
        if self.warnings:
            lines.append("⚠️ 告警:")
            for w in self.warnings:
                lines.append(f"  [{w['id']}] {w['reason']}")
        if self.boosts:
            lines.append(f"📈 加分: +{sum(b['boost'] for b in self.boosts)}")
        if self.reduces:
            lines.append(f"📉 减分: {sum(r['reduce'] for r in self.reduces)}")
        return "\n".join(lines) if lines else ""


def evaluate(context: Dict[str, Any], action_filter: str = None) -> HeuristicResult:
    """
    评估所有启用规则
    
    Args:
        context: 变量字典（由调用方注入）
        action_filter: 可选过滤，只评估特定action类型的规则
                      'buy' → 评估 BLOCK_BUY + BLOCK_ALL
                      'sell' → 评估 FORCE_SELL
                      'all' → 评估全部（默认）
    
    Returns:
        HeuristicResult
    """
    rules = _load_rules()
    result = HeuristicResult()
    
    # 注入时间变量
    now = datetime.now()
    time_ctx = {
        'hour': now.hour,
        'minute': now.minute,
        'weekday': now.weekday(),
        'day_of_month': now.day,
    }
    # context 优先（允许调用方覆盖时间做回测）
    merged = {**time_ctx, **context}
    
    # 兼容字段别名
    if 'five_dim' in merged and 'five_dim_total' not in merged:
        merged['five_dim_total'] = merged['five_dim']
    if 'five_dim_total' in merged and 'five_dim' not in merged:
        merged['five_dim'] = merged['five_dim_total']
    if 'sector_score' in merged and 'sector_heat' not in merged:
        merged['sector_heat'] = merged['sector_score']
    if 'market_pct' in merged and 'sh_index_pct' not in merged:
        merged['sh_index_pct'] = merged['market_pct']
    if 'consecutive_losses' in merged and 'consecutive_loss_count' not in merged:
        merged['consecutive_loss_count'] = merged['consecutive_losses']
    
    for rule in rules:
        rule_id = rule.get('id', '?')
        action = rule.get('action', '')
        trigger = rule.get('trigger', '')
        
        # action过滤
        if action_filter == 'buy' and action not in ('BLOCK_BUY', 'BLOCK_ALL', 'BLOCK_T',
                                                       'BOOST_SCORE', 'BOOST_PRIORITY',
                                                       'REDUCE_SCORE', 'WARN'):
            continue
        if action_filter == 'sell' and action not in ('FORCE_SELL', 'WARN'):
            continue
        
        # 评估触发条件
        if not _eval_trigger(trigger, merged):
            continue
        
        # 触发了
        result.triggered_rules.append(rule_id)
        reason = rule.get('reason', rule.get('name', ''))
        
        # 尝试格式化 reason 中的变量
        try:
            reason = reason.format(**merged)
        except (KeyError, ValueError, IndexError):
            pass  # 格式化失败就用原文
        
        entry = {'id': rule_id, 'name': rule.get('name', ''), 'reason': reason, 'source': rule.get('source', '')}
        
        if action in ('BLOCK_BUY', 'BLOCK_ALL', 'BLOCK_T'):
            result.vetoes.append(entry)
        elif action == 'FORCE_SELL':
            result.vetoes.append({**entry, 'force_sell': True})
        elif action == 'WARN':
            result.warnings.append(entry)
        elif action == 'BOOST_SCORE' or action == 'BOOST_PRIORITY':
            boost = rule.get('boost', 3)
            result.score_adjust += boost
            result.boosts.append({**entry, 'boost': boost})
        elif action == 'REDUCE_SCORE':
            reduce = rule.get('reduce', 2)
            result.score_adjust -= reduce
            result.reduces.append({**entry, 'reduce': -reduce})
    
    return result


def check_buy(context: Dict[str, Any]) -> Tuple[bool, str]:
    """
    建仓前快速检查 — 供 K2.6 后置校验使用
    
    Returns:
        (allowed, reason_if_blocked)
    """
    result = evaluate(context, action_filter='buy')
    if result.is_vetoed:
        reasons = '; '.join(v['reason'] for v in result.vetoes[:3])
        return False, reasons
    return True, ""


def check_sell(context: Dict[str, Any]) -> Tuple[bool, str]:
    """
    是否应该强制卖出
    
    Returns:
        (should_sell, reason)
    """
    result = evaluate(context, action_filter='sell')
    force_sells = [v for v in result.vetoes if v.get('force_sell')]
    if force_sells:
        reasons = '; '.join(v['reason'] for v in force_sells[:3])
        return True, reasons
    return False, ""


def get_score_adjustment(context: Dict[str, Any]) -> int:
    """获取五维评分调整值"""
    result = evaluate(context)
    return result.score_adjust


def format_active_rules() -> str:
    """返回当前启用规则摘要（供AI上下文注入）"""
    rules = _load_rules()
    lines = ["## 盘感规则（代码强制检查）"]
    for r in rules:
        lines.append(f"- [{r['id']}] {r['name']} ← {r.get('source','')}")
    return "\n".join(lines)


# ── 便捷测试 ──
if __name__ == '__main__':
    # 模拟一个退潮板块的建仓请求
    test_ctx = {
        'sector_phase': '退潮期',
        'sector_score': 25,
        'stock_chg': -1.5,
        'ma20_deviation': 0.01,
        'l2_bs_ratio': 0.95,
        'five_dim': 45,
        'turnover': 2.5,
        'avg_amplitude_5d': 4.0,
        'market_pct': -0.3,
        'pool_down_ratio': 0.4,
    }
    
    result = evaluate(test_ctx)
    print("=== 规则引擎测试 ===")
    print(f"否决: {result.is_vetoed}")
    print(f"触发规则: {result.triggered_rules}")
    print(f"分数调整: {result.score_adjust}")
    print()
    print(result.format_for_push())
