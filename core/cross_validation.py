"""
交叉验证检查清单
确保每次股票分析都执行多维度验证
"""

class CrossValidationChecklist:
    """股票分析交叉验证清单"""
    
    def __init__(self):
        self.checks = {
            'data_sources': False,      # 多数据源验证
            'news_check': False,        # 新闻事件核查
            'technical_confirm': False, # 技术量价确认
            'logic_consistency': False, # 逻辑一致性
        }
        self.results = {}
    
    def validate_data_sources(self, code: str, clickhouse_flow: float, tushare_main: float):
        """验证多数据源一致性"""
        diff = abs(clickhouse_flow - tushare_main)
        diff_pct = diff / max(abs(clickhouse_flow), abs(tushare_main), 1) * 100
        
        self.results['data_sources'] = {
            'clickhouse': clickhouse_flow,
            'tushare': tushare_main,
            'diff': diff,
            'diff_pct': diff_pct,
            'consistent': diff_pct < 50  # 差异<50%认为一致
        }
        
        self.checks['data_sources'] = True
        return self.results['data_sources']['consistent']
    
    def validate_news(self, code: str, news_list: list):
        """验证新闻事件"""
        has_negative = any(n.get('sentiment') == 'negative' or 
                          '跌' in n.get('title', '') or
                          '降' in n.get('title', '') or
                          '亏' in n.get('title', '')
                          for n in news_list)
        
        has_positive = any(n.get('sentiment') == 'positive'
                           for n in news_list)
        
        self.results['news_check'] = {
            'count': len(news_list),
            'has_negative': has_negative,
            'has_positive': has_positive,
            'news': [n.get('title', '')[:30] for n in news_list[:3]]
        }
        
        self.checks['news_check'] = True
        return has_negative, has_positive
    
    def validate_technical(self, code: str, price_change: float, volume_ratio: float):
        """验证技术量价关系"""
        # 价跌量增 = 危险信号
        # 价涨量增 = 健康信号
        
        if price_change < -5 and volume_ratio > 2:
            signal = 'dumping'  # 放量下跌
        elif price_change > 5 and volume_ratio > 2:
            signal = 'breakout'  # 放量突破
        elif abs(price_change) < 2 and volume_ratio < 0.8:
            signal = 'consolidation'  # 缩量整理
        else:
            signal = 'normal'
        
        self.results['technical_confirm'] = {
            'price_change': price_change,
            'volume_ratio': volume_ratio,
            'signal': signal
        }
        
        self.checks['technical_confirm'] = True
        return signal
    
    def validate_logic(self, flow_direction: str, price_trend: str, news_sentiment: str):
        """验证逻辑一致性"""
        # 资金流入 + 股价上涨 = 一致 ✅
        # 资金流入 + 股价下跌 = 矛盾 ⚠️ (需解释)
        # 资金流出 + 股价下跌 = 一致 ✅
        # 资金流出 + 股价上涨 = 矛盾 ⚠️ (需解释)
        
        consistent = (
            (flow_direction == 'in' and price_trend == 'up') or
            (flow_direction == 'out' and price_trend == 'down')
        )
        
        self.results['logic_consistency'] = {
            'flow': flow_direction,
            'price': price_trend,
            'news': news_sentiment,
            'consistent': consistent
        }
        
        self.checks['logic_consistency'] = True
        return consistent
    
    def generate_report(self) -> dict:
        """生成验证报告"""
        all_checked = all(self.checks.values())
        
        if not all_checked:
            return {
                'status': 'incomplete',
                'message': '验证未完成，缺少: %s' % [k for k, v in self.checks.items() if not v]
            }
        
        # 检查是否有矛盾
        issues = []
        
        if not self.results['data_sources'].get('consistent'):
            issues.append('数据源不一致')
        
        if self.results['news_check'].get('has_negative') and self.results['logic_consistency'].get('flow') == 'in':
            issues.append('利空新闻与资金流入矛盾')
        
        if not self.results['logic_consistency'].get('consistent'):
            issues.append('资金流向与股价走势矛盾')
        
        return {
            'status': 'passed' if not issues else 'warning',
            'issues': issues,
            'details': self.results
        }
    
    def print_checklist(self):
        """打印检查清单"""
        print('=' * 70)
        print('股票分析交叉验证清单')
        print('=' * 70)
        
        for name, checked in self.checks.items():
            status = 'OK' if checked else 'NG'
            print('%s %s' % (status, name))
        
        print()
        report = self.generate_report()
        print('验证结果: %s' % report.get('status'))
        
        if report.get('issues'):
            print('警告:')
            for issue in report['issues']:
                print('  - %s' % issue)

# 全局实例
checklist = CrossValidationChecklist()
