"""
FTS5 记忆搜索引擎 — 移植自 Hermes Agent 的 memory_manager
每次分析前自动搜索相关历史经验
"""
import sqlite3, os, glob, re
from typing import List, Dict

from core.database import DB_PATH

def init_fts():
    """初始化 FTS5 索引"""
    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.cursor()
    
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='memory_fts'")
    if not cur.fetchone():
        # FTS5 虚拟表
        cur.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                title, content, source, date,
                tokenize='unicode61 remove_diacritics 2'
            )
        """)
        print("FTS5 index created")
    
    conn.commit()
    conn.close()
    return True


def index_all_memories():
    """索引所有记忆文件"""
    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.cursor()
    
    init_fts()
    
    # Clear and rebuild
    cur.execute("DELETE FROM memory_fts")
    
    ws = '.'
    indexed = 0
    
    # MEMORY.md
    memory_path = os.path.join(ws, 'MEMORY.md')
    if os.path.exists(memory_path):
        with open(memory_path, encoding='utf-8') as f:
            content = f.read()
        _index_document(cur, 'MEMORY.md', content, 'system')
        indexed += 1
    
    # SOUL.md
    soul_path = os.path.join(ws, 'SOUL.md')
    if os.path.exists(soul_path):
        with open(soul_path, encoding='utf-8') as f:
            content = f.read()
        _index_document(cur, 'SOUL.md', content, 'system')
        indexed += 1
    
    # lessons.md
    lessons_path = os.path.join(ws, 'lessons.md')
    if os.path.exists(lessons_path):
        with open(lessons_path, encoding='utf-8') as f:
            content = f.read()
        _index_document(cur, 'lessons.md', content, 'lessons')
        indexed += 1
    
    # Memory files
    memory_dir = os.path.join(ws, 'memory')
    if os.path.exists(memory_dir):
        for f in glob.glob(memory_dir + '/*.md'):
            with open(f, encoding='utf-8') as fh:
                content = fh.read()
            fname = os.path.basename(f)
            # Extract date from filename or content
            date_match = re.search(r'(\d{4}-\d{2}-\d{2})', fname)
            date = date_match.group(1) if date_match else ''
            _index_document(cur, fname, content, 'daily', date)
            indexed += 1
    
    conn.commit()
    conn.close()
    return indexed


def _index_document(cur, title: str, content: str, source: str, date: str = ''):
    """索引单个文档，分段"""
    # 分段: 每段 <= 2000 字符
    paragraphs = content.split('\n\n')
    for para in paragraphs:
        para = para.strip()
        if len(para) < 10:
            continue
        try:
            cur.execute(
                "INSERT INTO memory_fts (title, content, source, date) VALUES (?, ?, ?, ?)",
                (title, para[:2000], source, date)
            )
        except Exception:
            pass


def search_memories(query: str, limit: int = 5) -> List[Dict]:
    """搜索相关记忆，中文用jieba分词+LIKE，英文用FTS5"""
    conn = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True)
    cur = conn.cursor()
    
    try:
        import jieba
        # 中文分词后拼接LIKE查询
        words = list(jieba.cut_for_search(query))
        keywords = [w for w in words if len(w) > 1][:5]
        if not keywords:
            keywords = query.split()[:3]
        
        # 构建LIKE查询
        like_clauses = ' OR '.join(["content LIKE '%' || ? || '%'" for _ in keywords])
        sql = f"SELECT title, content, source, date FROM memory_fts WHERE {like_clauses} LIMIT ?"
        
        results = []
        seen = set()
        for kw in keywords:
            try:
                cur.execute(
                    "SELECT title, content, source, date FROM memory_fts WHERE content LIKE '%' || ? || '%' LIMIT ?",
                    (kw, max(1, limit // len(keywords)))
                )
                for row in cur.fetchall():
                    c = row[1][:300]
                    if c not in seen:
                        seen.add(c)
                        results.append({'title': row[0], 'content': c, 'source': row[2], 'date': row[3]})
                        if len(results) >= limit:
                            break
            except Exception:
                continue
            if len(results) >= limit:
                break
        return results
    except ImportError:
        # Fallback: simple keyword LIKE
        keywords = [k for k in query.split() if len(k) > 1][:3]
        results = []
        for kw in keywords:
            try:
                cur.execute(
                    "SELECT title, content, source, date FROM memory_fts WHERE content LIKE '%' || ? || '%' LIMIT 3",
                    (kw,)
                )
                for row in cur.fetchall():
                    c = row[1][:300]
                    results.append({'title': row[0], 'content': c, 'source': row[2], 'date': row[3]})
            except Exception:
                continue
        return results[:limit]
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_relevant_context(question: str, stock_code: str = '') -> str:
    """获取与当前问题相关的记忆上下文 — 向量语义 + FTS5关键词双路"""
    contexts = []
    
    # 1. 向量语义搜索（概念级关联）
    try:
        from core.vector_memory import search_semantic as vec_search
        vec_results = vec_search(question, 5)
        for r in vec_results:
            contexts.append(f"[vec:{r['source']}] (sim:{r['score']:.2f})")
    except Exception:
        pass
    
    # 2. FTS5关键词搜索（精确匹配）
    try:
        from core.memory_fts import search_memories as fts_search
        fts_results = fts_search(question, 3)
        for r in fts_results:
            key = r['content'][:80]
            contexts.append(f"[fts:{r['source']}] {key}")
    except Exception:
        pass
    
    if contexts:
        return '\n'.join(contexts[:8])
    return ''


if __name__ == '__main__':
    init_fts()
    count = index_all_memories()
    print(f'Indexed {count} files')
    
    # Test search
    results = search_memories('止损 仓位 风险')
    print(f'\nSearch "止损 仓位 风险": {len(results)} results')
    for r in results:
        print(f'  [{r["source"]}] {r["content"][:100]}')
