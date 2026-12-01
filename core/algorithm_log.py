"""
K2.6分析算法记录 — 每次分析后自动提取决策逻辑
"""
import sqlite3, json, re
from datetime import datetime

from core.database import DB_PATH

def init_algorithm_log():
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS k26_algorithm_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, name TEXT,
            analysis_date TEXT,
            verdict TEXT,          -- buy/sell/hold
            confidence INTEGER,    -- 0-10
            factors_used TEXT,     -- JSON: 使用的因子列表
            weight_distribution TEXT, -- JSON: 各因子权重
            decision_chain TEXT,   -- 决策逻辑链文本
            data_quality_score INTEGER, -- 数据完整度
            result_recorded INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )
    """)
    conn.commit()
    conn.close()


def extract_algorithm_from_analysis(code: str, name: str, k26_response: str) -> dict:
    """从K2.6分析中提取算法逻辑"""
    init_algorithm_log()
    
    # 提取决策方向
    verdict = 'hold'
    if any(w in k26_response for w in ['买入', '建仓', 'buy', '推荐', '做多']):
        verdict = 'buy'
    elif any(w in k26_response for w in ['卖出', '清仓', 'sell', '减仓']):
        verdict = 'sell'
    
    # 提取置信度
    confidence = 5
    conf_match = re.search(r'信心[:\s]*(\d+)', k26_response)
    if conf_match:
        confidence = min(10, int(conf_match.group(1)))
    
    # 提取使用的因子
    factors = []
    factor_patterns = {
        'MA均线': ['MA20', 'MA5', '均线'],
        'L2资金': ['L2', '大单', '盘口', '净流入', '净流出'],
        '五维评分': ['五维', '5/16', '4/16'],
        'PE/PB估值': ['PE', 'PB', '估值'],
        '板块共振': ['板块', '板块主升', '板块退潮'],
        '市场状态': ['市场', '大盘', '上涨', '下跌'],
        '历史场景': ['历史', '相似', '曾出现'],
        '新闻情绪': ['新闻', '消息'],
        '股东筹码': ['股东', '筹码', '融资'],
        '技术形态': ['RSI', '布林', 'MACD', 'K线', '形态'],
    }
    for factor, keywords in factor_patterns.items():
        if any(kw in k26_response for kw in keywords):
            factors.append(factor)
    
    # 提取决策逻辑链（取分析中最有逻辑的一段）
    decision_chain = k26_response[:500]
    # 尝试提取"理由"或"因为"相关段落
    reason_match = re.search(r'(理由|因为|核心|逻辑|判断).*?(?=\n\n|\Z)', k26_response, re.DOTALL)
    if reason_match:
        decision_chain = reason_match.group(0)[:300]
    
    return {
        'code': code, 'name': name,
        'verdict': verdict, 'confidence': confidence,
        'factors': factors,
        'decision_chain': decision_chain[:300],
    }


def save_algorithm(analysis: dict):
    """保存K2.6分析算法到数据库"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    init_algorithm_log()
    
    cur.execute("""INSERT INTO k26_algorithm_log 
        (code, name, analysis_date, verdict, confidence, factors_used, decision_chain)
        VALUES (?,?,?,?,?,?,?)""",
        (analysis['code'], analysis['name'], datetime.now().strftime('%Y-%m-%d'),
         analysis['verdict'], analysis['confidence'],
         json.dumps(analysis.get('factors', []), ensure_ascii=False),
         analysis.get('decision_chain', '')[:300]))
    conn.commit()
    conn.close()


def get_algorithm_stats() -> dict:
    """统计K2.6分析算法的使用模式"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    
    cur.execute("SELECT COUNT(*) FROM k26_algorithm_log")
    total = cur.fetchone()[0]
    
    cur.execute("""SELECT verdict, COUNT(*) FROM k26_algorithm_log 
        GROUP BY verdict ORDER BY COUNT(*) DESC""")
    verdicts = {r[0]: r[1] for r in cur.fetchall()}
    
    # 最常用因子
    cur.execute("SELECT factors_used FROM k26_algorithm_log WHERE factors_used IS NOT NULL")
    all_factors = {}
    for (fjson,) in cur.fetchall():
        try:
            for f in json.loads(fjson):
                all_factors[f] = all_factors.get(f, 0) + 1
        except: pass
    
    conn.close()
    
    return {
        'total_analyses': total,
        'verdicts': verdicts,
        'top_factors': sorted(all_factors.items(), key=lambda x: -x[1])[:10],
    }


if __name__ == '__main__':
    init_algorithm_log()
    # 测试
    test = extract_algorithm_from_analysis('600206', '有研新材', 
        '有研新材减仓卖出。信心7/10。理由:五维4/16+L2净流出+PE90倍泡沫。止损29.20。')
    save_algorithm(test)
    print('Test saved:', test['verdict'], test['confidence'], test['factors'])
    stats = get_algorithm_stats()
    print('Stats:', json.dumps(stats, ensure_ascii=False, indent=2))
