"""
规则检查器 - Rule Checker
基于 error-driven-evolution skill
决策前扫描lessons.md，防止重复犯错
"""
import os
import re
from typing import List, Dict, Optional

class RuleChecker:
    """
    决策前规则扫描器
    
    使用方式：
        checker = RuleChecker()
        rules = checker.check_before_action('DATA', '给出买入建议')
    """
    
    def __init__(self, lessons_file: str = './lessons.md'):
        """
        初始化规则检查器
        
        Args:
            lessons_file: lessons.md文件路径
        """
        self.lessons_file = lessons_file
        self.rules = self._load_rules()
    
    def _load_rules(self) -> List[Dict]:
        """
        加载所有规则
        
        Returns:
            规则列表
        """
        rules = []
        
        if not os.path.exists(self.lessons_file):
            print(f'[RuleChecker] 警告: {self.lessons_file} 不存在')
            return rules
        
        try:
            with open(self.lessons_file, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # 解析规则格式
            # ### [分类] 标题
            # - **When**: 条件
            # - **Do**: 正确做法
            # - **Don't**: 错误做法
            # - **Why**: 原因
            # - **Added**: 日期
            
            pattern = r'###\s*\[(\w+)\]\s*(.+?)\n.*?\*\*When\*\*:\s*(.+?)\n.*?\*\*Do\*\*:\s*(.+?)\n.*?\*\*Don\'t\*\*:\s*(.+?)\n.*?\*\*Why\*\*:\s*(.+?)\n.*?\*\*Added\*\*:\s*(\d{4}-\d{2}-\d{2})'
            
            matches = re.findall(pattern, content, re.DOTALL | re.IGNORECASE)
            
            for match in matches:
                rules.append({
                    'category': match[0].upper(),
                    'title': match[1].strip(),
                    'when': match[2].strip(),
                    'do': match[3].strip(),
                    'dont': match[4].strip(),
                    'why': match[5].strip(),
                    'added': match[6]
                })
            
        except Exception as e:
            print(f'[RuleChecker] 加载规则失败: {e}')
        
        return rules
    
    def reload(self):
        """重新加载规则（文件更新后调用）"""
        self.rules = self._load_rules()
        print(f'[RuleChecker] 已重新加载，共 {len(self.rules)} 条规则')
    
    def check_before_action(self, category: str, context: str = '') -> List[Dict]:
        """
        行动前检查相关规则
        
        Args:
            category: 规则分类 (DATA/NEWS/EXEC/JUDGMENT等)
            context: 上下文信息（可选）
        
        Returns:
            相关规则列表
        """
        # 筛选相关分类的规则
        relevant_rules = [r for r in self.rules if r['category'] == category.upper()]
        
        if relevant_rules:
            print(f'\n[RuleChecker] 发现 {len(relevant_rules)} 条相关规则 [{category}]:')
            print('-' * 60)
            
            for i, rule in enumerate(relevant_rules, 1):
                print(f'{i}. [{rule["category"]}] {rule["title"]}')
                print(f'   When: {rule["when"]}')
                print(f'   Do: {rule["do"]}')
                print(f'   Don\'t: {rule["dont"]}')
                print()
            
            print('-' * 60)
        
        return relevant_rules
    
    def get_all_categories(self) -> List[str]:
        """获取所有规则分类"""
        categories = set(r['category'] for r in self.rules)
        return sorted(list(categories))
    
    def get_rules_by_category(self, category: str) -> List[Dict]:
        """获取指定分类的所有规则"""
        return [r for r in self.rules if r['category'] == category.upper()]
    
    def print_summary(self):
        """打印规则统计摘要"""
        print('\n[RuleChecker] 规则统计:')
        print('=' * 60)
        
        categories = self.get_all_categories()
        for cat in categories:
            count = len(self.get_rules_by_category(cat))
            print(f'  [{cat}]: {count} 条规则')
        
        print(f'  总计: {len(self.rules)} 条规则')
        print('=' * 60)


# 便捷函数
def check_before_buy():
    """给出买入建议前检查"""
    checker = RuleChecker()
    print('\n' + '='*60)
    print('[RuleChecker] 给出买入建议前检查')
    print('='*60)
    
    # 检查数据规则
    data_rules = checker.check_before_action('DATA')
    
    # 检查风险规则
    risk_rules = checker.check_before_action('RISK')
    
    print('\n⚠️ 必须确认以上规则后再给出建议！')
    print('='*60)
    
    return data_rules + risk_rules

def check_before_news_analysis():
    """分析新闻前检查"""
    checker = RuleChecker()
    return checker.check_before_action('NEWS', '分析新闻')

def check_before_push():
    """推送消息前检查"""
    checker = RuleChecker()
    return checker.check_before_action('EXEC', '推送消息')

def check_before_trade():
    """交易前全面检查"""
    checker = RuleChecker()
    print('\n' + '='*60)
    print('[RuleChecker] 交易前全面检查')
    print('='*60)
    
    # 检查所有相关分类
    categories = ['DATA', 'RISK', 'EXEC', 'JUDGMENT']
    all_rules = []
    
    for cat in categories:
        rules = checker.check_before_action(cat)
        all_rules.extend(rules)
    
    print(f'\n⚠️ 共 {len(all_rules)} 条规则需要确认！')
    print('确认无误后再执行交易。')
    print('='*60)
    
    return all_rules


# 全局实例（单例模式）
_rule_checker = None

def get_rule_checker() -> RuleChecker:
    """获取全局规则检查器实例"""
    global _rule_checker
    if _rule_checker is None:
        _rule_checker = RuleChecker()
    return _rule_checker


if __name__ == '__main__':
    # 测试
    print('规则检查器测试')
    print('=' * 60)
    
    checker = RuleChecker()
    checker.print_summary()
    
    print('\n测试：给出买入建议前检查')
    rules = checker.check_before_action('DATA')
    
    print('\n测试：分析新闻前检查')
    rules = checker.check_before_action('NEWS')
