#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
智能推理任务
每30分钟运行一次，生成板块轮动+情绪极值+消息验证报告
"""

import sys
sys.path.insert(0, '.')

import logging
from datetime import datetime

from agents.intelligence_engine import get_intelligence_engine
from core.feishu_bot import send_text_message

logger = logging.getLogger(__name__)


def run_intelligence_analysis():
    """
    运行智能推理分析
    
    调用方式:
    - 心跳任务: 每30分钟自动执行
    - 手动触发: python tasks/intelligence_analysis_task.py
    """
    try:
        logger.info("开始智能推理分析...")
        
        engine = get_intelligence_engine()
        report = engine.generate_intelligence_report()
        
        # 推送到飞书
        send_text_message(report)
        logger.info("智能推理报告已推送")
        
        return report
        
    except Exception as e:
        logger.error(f"智能推理任务失败: {e}")
        raise


def test_sector_rotation():
    """测试板块轮动检测"""
    from agents.intelligence_engine import IntelligenceEngine
    
    engine = IntelligenceEngine()
    moves = engine.detect_sector_rotation()
    
    print("\n板块轮动检测结果:")
    print("=" * 50)
    for move in moves:
        print(f"\n{move.sector}板块:")
        print(f"  平均涨幅: {move.move_pct:.2f}%")
        print(f"  领涨股: {len(move.leading_stocks)}只")
        print(f"  滞涨股: {len(move.lagging_stocks)}只")
        print(f"  机会评分: {move.opportunity_score}")
    
    engine.close()


def test_emotion_extremes():
    """测试情绪极值检测"""
    from agents.intelligence_engine import IntelligenceEngine
    
    engine = IntelligenceEngine()
    extremes = engine.detect_emotion_extremes()
    
    print("\n情绪极值检测结果:")
    print("=" * 50)
    for ex in extremes:
        print(f"\n{ex.sector}板块:")
        print(f"  类型: {ex.emotion_type}")
        print(f"  分数: {ex.emotion_score:.2f}")
        print(f"  预警: {ex.warning}")
    
    engine.close()


def test_news_verification():
    """测试新闻验证"""
    from agents.intelligence_engine import IntelligenceEngine
    
    engine = IntelligenceEngine()
    
    # 测试新闻
    test_title = "碳酸锂价格大涨，锂矿板块集体爆发"
    verified = engine.verify_news_credibility(test_title)
    
    print(f"\n新闻验证结果:")
    print("=" * 50)
    print(f"标题: {test_title}")
    print(f"可信度: {verified.credibility}%")
    print(f"状态: {verified.verification_status}")
    print(f"交叉来源: {verified.cross_sources}")
    print(f"影响评估: {verified.impact_assessment}")
    
    engine.close()


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='智能推理任务')
    parser.add_argument('--test-sector', action='store_true', help='测试板块轮动')
    parser.add_argument('--test-emotion', action='store_true', help='测试情绪极值')
    parser.add_argument('--test-verify', action='store_true', help='测试新闻验证')
    
    args = parser.parse_args()
    
    if args.test_sector:
        test_sector_rotation()
    elif args.test_emotion:
        test_emotion_extremes()
    elif args.test_verify:
        test_news_verification()
    else:
        report = run_intelligence_analysis()
        print(report)
