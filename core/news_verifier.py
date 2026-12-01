"""
新闻效果验证分析模块

收盘后验证新闻对板块/个股的实际影响，用于优化评分体系
"""

import json
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from core.news_storage import get_news_storage, NewsStorage
from core.tushare_client import ts_call


class NewsImpactVerifier:
    """新闻影响验证器"""
    
    def __init__(self):
        self.storage = get_news_storage()
    
    def verify_all_pending(self):
        """验证所有待验证的新闻"""
        # 获取最近24小时未验证的新闻
        pending_news = self.storage.get_unverified_news(hours=24)
        
        print(f"待验证新闻: {len(pending_news)} 条")
        
        for news in pending_news:
            try:
                self._verify_single(news)
            except Exception as e:
                print(f"验证失败 id={news.id}: {e}")
    
    def _verify_single(self, news):
        """验证单条新闻"""
        news_id = news.id
        crawl_time = datetime.strptime(news.crawl_time, '%Y-%m-%d %H:%M:%S')
        
        # 获取相关股票
        stocks = json.loads(news.related_stocks) if news.related_stocks else []
        sectors = json.loads(news.related_sectors) if news.related_sectors else []
        
        # 计算1小时后表现
        time_1h = crawl_time + timedelta(hours=1)
        stock_perf_1h = self._get_stock_performance(stocks, time_1h)
        sector_perf_1h = self._get_sector_performance(sectors, time_1h)
        
        # 计算1天后表现（如果已经过了1天）
        time_1d = crawl_time + timedelta(days=1)
        stock_perf_1d = None
        sector_perf_1d = None
        
        if datetime.now() > time_1d:
            stock_perf_1d = self._get_stock_performance(stocks, time_1d)
            sector_perf_1d = self._get_sector_performance(sectors, time_1d)
        
        # 计算预测准确度
        accuracy = self._calculate_accuracy(
            news.impact_score, news.sentiment,
            stock_perf_1h, sector_perf_1h
        )
        
        # 保存验证结果
        self.storage.verify_news_impact(
            news_id=news_id,
            sector_perf_1h=sector_perf_1h,
            sector_perf_1d=sector_perf_1d,
            stock_perf_1h=stock_perf_1h,
            stock_perf_1d=stock_perf_1d,
            accuracy=accuracy
        )
        
        print(f"✅ 已验证: {news.title[:30]}... 准确度: {accuracy:.2f}")
    
    def _get_stock_performance(self, stock_codes: List[str], 
                               target_time: datetime) -> Optional[Dict]:
        """获取股票在目标时间的表现"""
        if not stock_codes:
            return None
        
        result = {}
        date_str = target_time.strftime('%Y%m%d')
        
        for code in stock_codes[:3]:  # 最多3只
            try:
                # 获取分时数据或日线数据
                ts_code = f"{code}.SZ" if code.startswith(('0', '3')) else f"{code}.SH"
                
                # 获取当日行情
                df = ts_call('daily', ts_code=ts_code, trade_date=date_str)
                
                if df is not None and not df.empty:
                    row = df.iloc[0]
                    result[code] = {
                        'change': round(float(row.get('pct_chg', 0)), 2),
                        'close': round(float(row.get('close', 0)), 2),
                        'volume_ratio': round(float(row.get('vol', 0)) / 10000, 2)  # 万手
                    }
            except Exception as e:
                print(f"获取股票行情失败 {code}: {e}")
        
        return result if result else None
    
    def _get_sector_performance(self, sectors: List[str], 
                                target_time: datetime) -> Optional[Dict]:
        """获取板块在目标时间的表现"""
        if not sectors:
            return None
        
        # 板块名称到同花顺代码的映射
        sector_mapping = {
            'AI算力': '885908',
            '固态电池': '885908',  # 需要确认
            '机器人': '885908',
            '稀土': '885908',
            '芯片': '885908',
            '自动驾驶': '885908',
            '华为概念': '885908',
            '券商': '885908',
            '医药': '885908',
            '房地产': '885908'
        }
        
        result = {}
        date_str = target_time.strftime('%Y%m%d')
        
        for sector in sectors[:2]:  # 最多2个板块
            try:
                ths_code = sector_mapping.get(sector)
                if not ths_code:
                    continue
                
                # 获取板块行情
                df = ts_call('ths_daily', ts_code=ths_code, 
                           start_date=date_str, end_date=date_str)
                
                if df is not None and not df.empty:
                    row = df.iloc[0]
                    result[sector] = {
                        'change': round(float(row.get('pct_change', 0)), 2),
                        'leading': row.get('leading_stock', ''),
                        'leading_change': round(float(row.get('leading_change', 0)), 2)
                    }
            except Exception as e:
                print(f"获取板块行情失败 {sector}: {e}")
        
        return result if result else None
    
    def _calculate_accuracy(self, impact_score: int, sentiment: str,
                           stock_perf: Dict, sector_perf: Dict) -> float:
        """计算预测准确度"""
        scores = []
        
        # 基于个股表现计算
        if stock_perf:
            for code, perf in stock_perf.items():
                change = perf.get('change', 0)
                
                # 高影响力新闻应该对应较大波动
                if impact_score >= 70:
                    if abs(change) >= 2:  # 2%以上波动
                        scores.append(1.0)
                    elif abs(change) >= 1:
                        scores.append(0.6)
                    else:
                        scores.append(0.3)
                elif impact_score >= 50:
                    if abs(change) >= 1:
                        scores.append(1.0)
                    elif abs(change) >= 0.5:
                        scores.append(0.7)
                    else:
                        scores.append(0.4)
                else:
                    if abs(change) < 1:  # 低影响力应该波动小
                        scores.append(0.8)
                    else:
                        scores.append(0.5)
        
        # 基于板块表现计算
        if sector_perf:
            for sector, perf in sector_perf.items():
                change = perf.get('change', 0)
                
                if impact_score >= 70:
                    if abs(change) >= 1.5:
                        scores.append(1.0)
                    elif abs(change) >= 0.8:
                        scores.append(0.7)
                    else:
                        scores.append(0.4)
                else:
                    if abs(change) >= 0.5:
                        scores.append(0.8)
                    else:
                        scores.append(0.6)
        
        if not scores:
            return 0.5  # 默认中等准确度
        
        return sum(scores) / len(scores)
    
    def generate_daily_report(self) -> str:
        """生成每日验证报告"""
        stats = self.storage.get_news_stats(days=1)
        
        report = f"""
📊 新闻系统验证报告 ({datetime.now().strftime('%Y-%m-%d')})
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

【今日统计】
总新闻数: {stats['total']}
来源分布: {stats['sources']}
平均影响力: {stats['avg_impact_score']}
已验证: {stats['verified_count']}
平均准确度: {stats['avg_accuracy']}

【板块效果分析】
"""
        
        # 分析各板块
        sectors = ['AI算力', '固态电池', '机器人', '稀土']
        for sector in sectors:
            analysis = self.storage.get_sector_impact_analysis(sector, days=7)
            if 'message' not in analysis:
                report += f"""
{sector}:
  相关新闻: {analysis['total_news']}条
  高影响力: {analysis['high_impact_news']}条
  预测准确率: {analysis['accuracy_rate']}%
  建议: {analysis['suggestion']}
"""
        
        report += "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        return report
    
    def suggest_parameter_adjustments(self) -> List[Dict]:
        """建议参数调整"""
        suggestions = []
        
        # 分析各板块准确率
        sectors = ['AI算力', '固态电池', '机器人', '稀土']
        
        for sector in sectors:
            analysis = self.storage.get_sector_impact_analysis(sector, days=7)
            if 'message' in analysis:
                continue
            
            accuracy = analysis['accuracy_rate']
            
            if accuracy < 50:
                suggestions.append({
                    'sector': sector,
                    'issue': '准确率过低',
                    'current_accuracy': accuracy,
                    'suggestion': f'降低{sector}相关新闻的基础评分5-10分',
                    'priority': 'high'
                })
            elif accuracy < 60:
                suggestions.append({
                    'sector': sector,
                    'issue': '准确率偏低',
                    'current_accuracy': accuracy,
                    'suggestion': f'调整{sector}关键词权重',
                    'priority': 'medium'
                })
            elif accuracy > 80:
                suggestions.append({
                    'sector': sector,
                    'issue': '准确率优秀',
                    'current_accuracy': accuracy,
                    'suggestion': f'可适当提高{sector}新闻敏感度',
                    'priority': 'low'
                })
        
        return suggestions


# 收盘后验证入口
def verify_news_after_close():
    """收盘后验证新闻效果"""
    print("\n🔍 开始验证新闻影响...")
    verifier = NewsImpactVerifier()
    verifier.verify_all_pending()
    
    # 生成报告
    report = verifier.generate_daily_report()
    print(report)
    
    # 参数调整建议
    suggestions = verifier.suggest_parameter_adjustments()
    if suggestions:
        print("\n💡 参数调整建议:")
        for s in suggestions:
            print(f"  [{s['priority']}] {s['sector']}: {s['suggestion']}")
    
    return report


if __name__ == "__main__":
    verify_news_after_close()
