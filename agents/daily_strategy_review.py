#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日策略复盘与进化任务
收盘后自动运行，分析当日交易，生成策略改进建议报告

流程：
1. 分析当日完成的交易
2. 对比当前策略 vs 模拟改进策略
3. 生成报告推送主人确认
4. 主人确认后才替换策略
"""

import sys
sys.path.insert(0, '.')

import json
import sqlite3
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass
from core.database import DB_PATH
from core.feishu_bot import send_text_message
from agents.stock_strategy_table import load_strategy_table


@dataclass
class StrategyComparison:
    """策略对比结果"""
    strategy_name: str
    current_return: float
    simulated_return: float
    improvement: float  # 改进幅度
    confidence: int
    recommendation: str
    risk_note: str


class DailyStrategyReview:
    """每日策略复盘"""
    
    def __init__(self):
        self.conn = sqlite3.connect(DB_PATH)
        self.conn.row_factory = sqlite3.Row
        
    def __del__(self):
        if hasattr(self, 'conn'):
            self.conn.close()
    
    def get_today_trades(self) -> List[Dict]:
        """获取今日完成的交易"""
        cursor = self.conn.cursor()
        today = datetime.now().strftime('%Y-%m-%d')
        
        cursor.execute('''
            SELECT 
                td.id, td.ts_code, td.name, td.strategy_type,
                td.current_price as entry_price, td.decision_time,
                td.trigger_signals, td.decision_reason,
                tr.exit_price, tr.exit_time, tr.profit_pct,
                tr.holding_days, tr.result_type, tr.strategy_match
            FROM trade_decisions td
            JOIN trade_results tr ON td.id = tr.decision_id
            WHERE date(tr.exit_time) = ?
            ORDER BY tr.exit_time DESC
        ''', (today,))
        
        trades = []
        for row in cursor.fetchall():
            trades.append({
                'id': row['id'],
                'ts_code': row['ts_code'],
                'name': row['name'],
                'strategy_type': row['strategy_type'] or 'unknown',
                'entry_price': row['entry_price'],
                'exit_price': row['exit_price'],
                'profit_pct': row['profit_pct'],
                'holding_days': row['holding_days'],
                'result_type': row['result_type'],
                'strategy_match': row['strategy_match']
            })
        
        return trades
    
    def analyze_strategy_effectiveness(self, trades: List[Dict]) -> Dict:
        """分析各策略有效性"""
        strategy_stats = {}
        
        for trade in trades:
            st = trade['strategy_type']
            if st not in strategy_stats:
                strategy_stats[st] = {
                    'total': 0, 'wins': 0, 'total_return': 0,
                    'trades': []
                }
            
            strategy_stats[st]['total'] += 1
            strategy_stats[st]['total_return'] += trade['profit_pct']
            strategy_stats[st]['trades'].append(trade)
            
            if trade['profit_pct'] > 0:
                strategy_stats[st]['wins'] += 1
        
        # 计算胜率
        for st, stats in strategy_stats.items():
            stats['win_rate'] = stats['wins'] / stats['total'] * 100 if stats['total'] > 0 else 0
            stats['avg_return'] = stats['total_return'] / stats['total'] if stats['total'] > 0 else 0
        
        return strategy_stats
    
    def simulate_improved_strategy(self, trade: Dict) -> Dict:
        """
        模拟改进后的策略表现
        基于历史数据，假设使用优化后的参数
        """
        current_profit = trade['profit_pct']
        
        # 模拟改进策略（示例逻辑）
        # 实际应根据具体策略类型和历史数据训练
        simulated = {
            'entry_price_optimized': trade['entry_price'] * 0.995,  # 假设能买到更低
            'exit_price_optimized': trade['exit_price'] * 1.01,     # 假设能卖更高
            'holding_days_optimized': max(1, trade['holding_days'] - 1)
        }
        
        # 计算模拟收益
        sim_profit = (simulated['exit_price_optimized'] - simulated['entry_price_optimized']) / simulated['entry_price_optimized'] * 100
        
        return {
            'current_profit': current_profit,
            'simulated_profit': sim_profit,
            'improvement': sim_profit - current_profit,
            'entry_diff': (simulated['entry_price_optimized'] - trade['entry_price']) / trade['entry_price'] * 100,
            'exit_diff': (simulated['exit_price_optimized'] - trade['exit_price']) / trade['exit_price'] * 100
        }
    
    def generate_comparison_report(self) -> Tuple[str, List[StrategyComparison]]:
        """生成策略对比报告"""
        trades = self.get_today_trades()
        
        if not trades:
            return "今日无完成交易，无需复盘", []
        
        # 分析当前策略效果
        strategy_stats = self.analyze_strategy_effectiveness(trades)
        
        # 模拟改进策略
        comparisons = []
        for st, stats in strategy_stats.items():
            if stats['total'] < 1:
                continue
            
            current_avg = stats['avg_return']
            
            # 模拟改进（基于历史学习数据）
            simulated_avg = self._simulate_with_learning(st, current_avg)
            improvement = simulated_avg - current_avg
            
            # 判断是否有显著改进
            if improvement > 1.0 and stats['win_rate'] < 60:
                recommendation = "建议优化"
                confidence = min(70, int(improvement * 20))
            elif improvement > 0.5:
                recommendation = "可尝试优化"
                confidence = min(60, int(improvement * 15))
            else:
                recommendation = "保持当前"
                confidence = 50
            
            comparisons.append(StrategyComparison(
                strategy_name=st,
                current_return=current_avg,
                simulated_return=simulated_avg,
                improvement=improvement,
                confidence=confidence,
                recommendation=recommendation,
                risk_note=self._get_risk_note(st, stats)
            ))
        
        # 生成报告文本
        report = self._format_report(trades, strategy_stats, comparisons)
        
        return report, comparisons
    
    def _simulate_with_learning(self, strategy_type: str, current_avg: float) -> float:
        """基于学习数据模拟改进效果"""
        cursor = self.conn.cursor()
        
        # 查询该策略的历史学习记录
        cursor.execute('''
            SELECT AVG(improvement_pct) as avg_improvement
            FROM strategy_stats
            WHERE strategy_type = ? AND date >= date('now', '-30 days')
        ''', (strategy_type,))
        
        row = cursor.fetchone()
        historical_improvement = row['avg_improvement'] or 0
        
        # 保守估计：历史改进的50%应用到当前
        simulated = current_avg + historical_improvement * 0.5
        
        return simulated
    
    def _get_risk_note(self, strategy_type: str, stats: Dict) -> str:
        """获取风险提示"""
        if stats['total'] < 3:
            return "样本量不足，建议继续观察"
        if stats['win_rate'] < 40:
            return "胜率偏低，需谨慎优化"
        if stats['avg_return'] < 0:
            return "当前策略亏损，建议暂停或大幅调整"
        return "风险可控"
    
    def _format_report(self, trades: List[Dict], stats: Dict, comparisons: List[StrategyComparison]) -> str:
        """格式化报告"""
        today = datetime.now().strftime('%Y-%m-%d')
        
        report = f"""📊 {today} 策略复盘报告
========================================

【今日交易汇总】
总交易: {len(trades)}笔
"""
        
        for trade in trades:
            emoji = "✅" if trade['profit_pct'] > 0 else "❌"
            report += f"{emoji} {trade['name']}({trade['ts_code']}): {trade['profit_pct']:+.2f}% ({trade['strategy_type']})\n"
        
        report += "\n【策略效果分析】\n"
        for st, s in stats.items():
            report += f"\n{st}:\n"
            report += f"  胜率: {s['win_rate']:.1f}% ({s['wins']}/{s['total']})\n"
            report += f"  平均收益: {s['avg_return']:+.2f}%\n"
        
        # 添加策略微调表
        report += "\n【当前策略微调表】\n"
        report += f"{'股票':<12} {'止损':<8} {'止盈':<8} {'仓位':<8} {'备注'}\n"
        report += "-" * 60 + "\n"
        strategies = load_strategy_table()
        if not strategies:
            report += "未提供本地策略表。\n"
        for config in strategies.values():
            report += f"{config.name:<10} {config.stop_loss:>+5}%  {config.take_profit:>+5}%  {config.position_ratio*100:>5.0f}%  {config.notes[:20]}\n"
        
        report += "\n【策略改进建议】\n"
        
        needs_confirm = []
        for comp in comparisons:
            if comp.recommendation in ["建议优化", "可尝试优化"]:
                needs_confirm.append(comp)
                report += f"\n🔔 {comp.strategy_name}\n"
                report += f"  当前收益: {comp.current_return:+.2f}%\n"
                report += f"  模拟改进: {comp.simulated_return:+.2f}% (+{comp.improvement:.2f}%)\n"
                report += f"  信心度: {comp.confidence}%\n"
                report += f"  建议: {comp.recommendation}\n"
                report += f"  风险: {comp.risk_note}\n"
        
        if needs_confirm:
            report += "\n========================================\n"
            report += "⚠️ 需要您确认的策略优化:\n"
            for i, comp in enumerate(needs_confirm, 1):
                report += f"{i}. {comp.strategy_name} - {comp.recommendation}\n"
            report += "\n回复 '确认优化 {策略名}' 应用改进\n"
            report += "回复 '忽略' 保持当前策略\n"
        else:
            report += "\n当前策略表现良好，无需调整\n"
        
        return report
    
    def save_pending_optimization(self, comparisons: List[StrategyComparison]):
        """保存待确认的优化方案"""
        cursor = self.conn.cursor()
        
        for comp in comparisons:
            if comp.recommendation in ["建议优化", "可尝试优化"]:
                cursor.execute('''
                    INSERT INTO strategy_learnings (
                        learning_type, strategy_type, trade_date,
                        lesson_summary, actionable_insight,
                        param_adjustments, confidence, applied
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                ''', (
                    'optimization_pending',
                    comp.strategy_name,
                    datetime.now().strftime('%Y-%m-%d'),
                    f'当前收益{comp.current_return:+.2f}%, 模拟改进{comp.simulated_return:+.2f}%',
                    f'{comp.recommendation}: {comp.risk_note}',
                    json.dumps({
                        'improvement': comp.improvement,
                        'confidence': comp.confidence,
                        'current_return': comp.current_return,
                        'simulated_return': comp.simulated_return
                    }),
                    comp.confidence
                ))
        
        self.conn.commit()
    
    def apply_optimization(self, strategy_name: str) -> bool:
        """应用确认的优化方案"""
        cursor = self.conn.cursor()
        
        # 查找待确认的优化
        cursor.execute('''
            SELECT id, param_adjustments, confidence
            FROM strategy_learnings
            WHERE strategy_type = ? AND learning_type = 'optimization_pending' AND applied = 0
            ORDER BY created_at DESC LIMIT 1
        ''', (strategy_name,))
        
        row = cursor.fetchone()
        if not row:
            return False
        
        # 记录参数调整历史
        cursor.execute('''
            INSERT INTO strategy_params_history (
                param_name, old_value, new_value, change_reason, based_on_learning_id
            ) VALUES (?, ?, ?, ?, ?)
        ''', (
            f'{strategy_name}_params',
            'current',
            row['param_adjustments'],
            f'用户确认应用优化方案 (学习ID: {row["id"]})',
            row['id']
        ))
        
        # 标记为已应用
        cursor.execute('''
            UPDATE strategy_learnings
            SET applied = 1, applied_at = datetime('now')
            WHERE id = ?
        ''', (row['id'],))
        
        self.conn.commit()
        return True


def run_daily_review():
    """运行每日复盘"""
    reviewer = DailyStrategyReview()
    
    # 生成对比报告
    report, comparisons = reviewer.generate_comparison_report()
    
    # 保存待确认优化
    if comparisons:
        reviewer.save_pending_optimization(comparisons)
    
    # 推送到飞书
    send_text_message(report)
    
    return report


def confirm_optimization(strategy_name: str) -> str:
    """用户确认应用优化"""
    reviewer = DailyStrategyReview()
    
    if reviewer.apply_optimization(strategy_name):
        return f"✅ 已应用 {strategy_name} 的优化方案"
    else:
        return f"❌ 未找到 {strategy_name} 的待确认优化方案"


if __name__ == '__main__':
    # 测试运行
    report = run_daily_review()
    print(report)
