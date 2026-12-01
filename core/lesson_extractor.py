"""
自动经验提取器 — 每次K2.6分析后提取关键经验
移植自 Hermes 的 skill self-improvement 模式
"""
import sys, os, re
from datetime import datetime
sys.path.insert(0, '.')

LESSONS_PATH = './lessons.md'

def extract_lessons_from_analysis(k26_response: str, code: str, name: str) -> str:
    """从K2.6分析中提取经验，写入lessons.md"""
    
    # 提取关键信息
    verdict = ''
    if '买入' in k26_response or '建仓' in k26_response or 'buy' in k26_response.lower():
        verdict = '推荐买入'
    elif '卖出' in k26_response or '清仓' in k26_response:
        verdict = '推荐卖出'
    elif '观望' in k26_response or '不买' in k26_response or '不建仓' in k26_response:
        verdict = '建议观望'
    
    # 提取K2.6认为的关键因子
    key_factors = []
    for keyword in ['MA20', '五维', '择时偏空', '择时偏多', 'L2流入', 'L2流出',
                    '主力净流入', '主力净流出', '板块主升', '板块退潮',
                    '均线粘合', '放量突破', '缩量回调', 'RSI超买', 'RSI超卖',
                    '长上影', '长下影', '涨停', '跌停', '高开', '低开']:
        if keyword in k26_response:
            key_factors.append(keyword)
    
    # 提取信心分
    confidence = ''
    conf_match = re.search(r'信心[:\s]*(\d+)', k26_response)
    if conf_match:
        confidence = conf_match.group(1)
    
    # 格式化为经验条目
    today = datetime.now().strftime('%Y-%m-%d')
    factors_str = ', '.join(key_factors[:5]) if key_factors else 'N/A'
    
    lesson = f"""
### [{today}] {name}({code}) — {verdict} — 信心{confidence}/10
- **关键因子**: {factors_str}
- **分析摘要**: {k26_response[:200]}...
"""
    return lesson


def save_lesson(lesson: str):
    """追加经验到lessons.md，去重"""
    if not os.path.exists(LESSONS_PATH):
        with open(LESSONS_PATH, 'w', encoding='utf-8') as f:
            f.write('# 历史经验\n\n')
            f.write(lesson)
        return True
    
    with open(LESSONS_PATH, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # 去重：检查同一天同一股票
    today = datetime.now().strftime('%Y-%m-%d')
    if f'[{today}]' in content and lesson[:60] in content:
        return False  # 已存在
    
    with open(LESSONS_PATH, 'a', encoding='utf-8') as f:
        f.write(lesson)
    return True


if __name__ == '__main__':
    # 测试
    test_response = """有研新材600206 观望。五维4/16信号弱，择时0B/1S偏空禁止买入。
    MA20=26.70下方运行，L2连续2日净流出。板块固态电池虽在主升期但个股资金背离。
    信心7/10。建议等MA20收复或L2转向再考虑。"""
    
    lesson = extract_lessons_from_analysis(test_response, '600206', '有研新材')
    print(lesson)
