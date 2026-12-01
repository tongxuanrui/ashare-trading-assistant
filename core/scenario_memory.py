"""
场景记忆匹配器 — 移植自 Hermes Holographic Memory
不用全息向量，用特征哈希+相似度匹配实现同效果
"""
import sqlite3, json, hashlib, math
from datetime import datetime
from typing import List, Dict

from core.database import DB_PATH

# 特征维度 (概念哈希表)
FEATURE_DIM = 64

def _hash_feature(word: str, dim: int = FEATURE_DIM) -> list:
    """确定性特征哈希 → 64位二值向量"""
    h = hashlib.sha256(word.encode()).digest()
    bits = []
    for byte in h[:dim//8]:
        for bit_idx in range(8):
            bits.append(1 if (byte >> bit_idx) & 1 else 0)
    return bits[:dim]

def _cosine_similarity(a: list, b: list) -> float:
    """余弦相似度"""
    dot = sum(x*y for x,y in zip(a,b))
    norm_a = math.sqrt(sum(x*x for x in a))
    norm_b = math.sqrt(sum(y*y for y in b))
    return dot / (norm_a * norm_b) if norm_a > 0 and norm_b > 0 else 0

def _features_to_vector(features: list) -> list:
    """多个特征合并(捆绑/bundle) → 多数表决"""
    if not features:
        return [0] * FEATURE_DIM
    dim = len(features[0])
    result = []
    for i in range(dim):
        ones = sum(f[i] for f in features)
        result.append(1 if ones > len(features) / 2 else 0)
    return result

# ── 场景存储 ──
def init_scenario_db():
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_scenarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, name TEXT,
            scenario_type TEXT,  -- 'breakout', 'reversal', 'crash'...
            features_hash TEXT,   -- JSON: 特征哈希的base64
            features_list TEXT,   -- JSON: 原始特征列表
            result TEXT,          -- 'up', 'down', 'flat'
            result_detail TEXT,   -- 具体描述
            confidence INTEGER,   -- 0-100
            trade_date TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )
    """)
    conn.commit()
    conn.close()

# ── 记录场景 ──
def record_scenario(code: str, name: str, features: List[str], 
                    result: str, result_detail: str, confidence: int):
    """记录一个分析场景及其结果"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    
    # 特征哈希化
    hashes = [_hash_feature(f) for f in features]
    hash_json = json.dumps(hashes)
    features_json = json.dumps(features)
    
    # 判断场景类型
    scenario_type = 'general'
    if '均线粘合' in features_json and 'L2蓄力' in features_json:
        scenario_type = 'breakout'
    elif 'L2转正' in features_json or 'L2反转' in features_json:
        scenario_type = 'reversal'
    elif '跌停' in features_json or '暴跌' in features_json:
        scenario_type = 'crash'
    
    cur.execute("""INSERT INTO stock_scenarios 
        (code, name, scenario_type, features_hash, features_list, 
         result, result_detail, confidence, trade_date)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        (code, name, scenario_type, hash_json, features_json,
         result, result_detail, confidence, datetime.now().strftime('%Y-%m-%d')))
    conn.commit()
    conn.close()


# ── 查询相似场景 ──
def find_similar_scenarios(features: List[str], limit: int = 3) -> List[Dict]:
    """找到与当前特征相似的过往场景"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("SELECT code, name, scenario_type, features_hash, features_list, result, result_detail, confidence FROM stock_scenarios ORDER BY id DESC LIMIT 200")
    rows = cur.fetchall()
    conn.close()
    
    current_vec = _features_to_vector([_hash_feature(f) for f in features])
    
    scored = []
    for row in rows:
        code, name, stype, hashes_json, features_list, result, detail, conf = row
        try:
            stored_hashes = json.loads(hashes_json)
            stored_vec = _features_to_vector(stored_hashes)
            similarity = _cosine_similarity(current_vec, stored_vec)
            # 加分: 同类型
            if stype == 'breakout' and any('均线粘合' in f for f in features):
                similarity += 0.1
            scored.append((similarity, {
                'code': code, 'name': name, 'type': stype,
                'features': json.loads(features_list) if features_list else [],
                'result': result, 'detail': detail,
                'confidence': conf, 'similarity': round(similarity, 2)
            }))
        except:
            continue
    
    scored.sort(key=lambda x: -x[0])
    return [s[1] for s in scored[:limit] if s[0] > 0.3]


# ── 提取当前分析的特征 ──
def extract_features(k26_response: str, code: str, name: str) -> List[str]:
    """从K2.6分析中提取特征标签"""
    features = [code, name]
    
    feature_map = {
        'MA20': ['MA20', '均线'],
        'MA粘合': ['粘合', 'MA5=MA20'],
        'L2流入': ['L2净流入', 'L2买', '净买入'],
        'L2流出': ['L2净流出', 'L2卖', '净卖出'],
        '板块主升': ['主升期', '主升'],
        '板块退潮': ['退潮', '出货'],
        '择时偏多': ['择时偏多', '多B', '买入信号'],
        '择时偏空': ['择时偏空', '多S', '卖出信号'],
        'RSI超买': ['RSI超买', 'RSI>70'],
        'RSI超卖': ['RSI超卖', 'RSI<30'],
        '放量': ['放量', '巨量', '量增'],
        '缩量': ['缩量', '量减', '无量'],
        '高开': ['高开'],
        '低开': ['低开'],
        '涨停': ['涨停'],
        '跌停': ['跌停'],
    }
    
    for feat, keywords in feature_map.items():
        for kw in keywords:
            if kw in k26_response:
                features.append(feat)
                break
    
    return features


if __name__ == '__main__':
    init_scenario_db()
    
    # 测试: 记录一个场景
    record_scenario('600536', '中国软件',
        ['MA粘合', 'L2蓄力', '板块主升', '缩量横盘'],
        'up', '次日涨停+10%', 90)
    
    # 测试: 查找相似场景
    similar = find_similar_scenarios(['MA粘合', 'L2蓄力', '板块主升'])
    for s in similar:
        print(f'{s["name"]} {s["type"]} → {s["result"]} ({s["similarity"]})')
