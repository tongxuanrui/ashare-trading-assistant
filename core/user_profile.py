"""
用户偏好追踪器 — 移植自 Hermes Honcho 方言用户建模
从对话中学习交易偏好、风险承受度、操作风格
"""
import sqlite3, json, re
from datetime import datetime

from core.database import DB_PATH

def init_preference_db():
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS user_preferences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner TEXT DEFAULT 'default',
            category TEXT,        -- 'risk', 'style', 'frequency', 'size'
            preference TEXT,       -- 具体偏好
            confidence INTEGER,   -- 确信度 0-100
            evidence TEXT,        -- 证据来源
            updated_at TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS user_behavior_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner TEXT DEFAULT 'default',
            action TEXT,          -- 'buy', 'sell', 'hold', 'ask', 'ignore'
            code TEXT, name TEXT,
            context TEXT,         -- 操作时的上下文
            price REAL,
            result TEXT,          -- 事后结果
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )
    """)
    conn.commit()
    conn.close()


# ── 从对话中学习偏好 ──
def learn_from_interaction(user_message: str, my_response: str, code: str = '', action: str = ''):
    """从一次交互中提取偏好信号"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    
    # 检测交易风格偏好
    if '做T' in user_message or '短线' in user_message or '超短' in user_message:
        _upsert_preference(cur, 'style', '超短做T', 95, '用户明确表述')
    
    if '长期' in user_message or '持有' in user_message:
        _upsert_preference(cur, 'style', '长期持有', 60, '用户提及')
    
    # 检测风险偏好
    if '止损' in my_response:
        stop_match = re.search(r'止损[:\s]*(\d+[\.\d]*)', my_response)
        if stop_match:
            _upsert_preference(cur, 'risk', '有止损习惯', 80, 'K2.6分析中多次出现止损')
    
    # 检测仓位偏好
    pos_match = re.search(r'仓位[:\s]*(\d+)%', my_response)
    if pos_match:
        pct = int(pos_match.group(1))
        label = '轻仓' if pct < 20 else ('中仓' if pct < 50 else '重仓')
        _upsert_preference(cur, 'size', label, 70, 'K2.6推荐仓位%d%%' % pct)
    
    # 记录行为
    if action:
        cur.execute("""INSERT INTO user_behavior_log 
            (owner, action, code, name, context) VALUES (?,?,?,?,?)""",
            ('default', action, code, '', user_message[:100]))
    
    conn.commit()
    conn.close()


def _upsert_preference(cur, category, preference, confidence, evidence):
    """更新或插入偏好"""
    cur.execute("""SELECT id, confidence FROM user_preferences 
        WHERE owner='default' AND category=? AND preference=?""",
        (category, preference))
    row = cur.fetchone()
    if row:
        # 提升确信度
        new_conf = min(100, row[1] + 5)
        cur.execute("""UPDATE user_preferences SET confidence=?, evidence=?, updated_at=?
            WHERE id=?""", (new_conf, evidence, datetime.now().isoformat(), row[0]))
    else:
        cur.execute("""INSERT INTO user_preferences (owner, category, preference, confidence, evidence, updated_at)
            VALUES ('default',?,?,?,?,?)""",
            (category, preference, confidence, evidence, datetime.now().isoformat()))


# ── 获取用户画像 ──
def get_user_profile(owner: str = 'default') -> dict:
    """获取当前用户画像"""
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    
    cur.execute("""SELECT category, preference, confidence 
        FROM user_preferences WHERE owner=? ORDER BY confidence DESC""", (owner,))
    prefs = cur.fetchall()
    
    cur.execute("""SELECT action, COUNT(*) as cnt 
        FROM user_behavior_log WHERE owner=? GROUP BY action ORDER BY cnt DESC""", (owner,))
    behaviors = cur.fetchall()
    
    conn.close()
    
    profile = {
        'style': [p[1] for p in prefs if p[0] == 'style'][:2],
        'risk': [p[1] for p in prefs if p[0] == 'risk'][:2],
        'size': [p[1] for p in prefs if p[0] == 'size'][:2],
        'behaviors': {b[0]: b[1] for b in behaviors},
        'total_prefs': len(prefs),
    }
    
    return profile


def profile_to_prompt(profile: dict) -> str:
    """将用户画像转为提示词片段"""
    parts = []
    if profile.get('style'):
        parts.append('交易风格: ' + ', '.join(profile['style']))
    if profile.get('risk'):
        parts.append('风控: ' + ', '.join(profile['risk']))
    if profile.get('size'):
        parts.append('仓位: ' + ', '.join(profile['size']))
    
    if parts:
        return '【用户画像】' + ' | '.join(parts)
    return ''


if __name__ == '__main__':
    init_preference_db()
    learn_from_interaction('有研新材可以做T吗', '可以轻仓试,止损28.20', '600206')
    profile = get_user_profile()
    print(json.dumps(profile, ensure_ascii=False, indent=2))
    print(profile_to_prompt(profile))
