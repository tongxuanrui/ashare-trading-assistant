"""
Chroma 向量记忆引擎 — 语义搜索替代关键词搜索
概念级关联: "光伏" 自动联想 [硅料,通威,新能源,产能过剩]
"""
import os, json, sqlite3
from typing import List, Dict

from core.database import DB_PATH
VECTOR_DIR = './chroma_data'

# ── Chroma层 ──
def _get_chroma():
    """延迟加载Chroma"""
    import chromadb
    return chromadb.PersistentClient(path=VECTOR_DIR)

def init_vector_store():
    """初始化向量存储"""
    try:
        client = _get_chroma()
        col = client.get_or_create_collection(
            name="stock_memory",
            metadata={"hnsw:space": "cosine"}
        )
        return col
    except Exception as e:
        print(f"Chroma init: {e}")
        return None

def index_all_to_vectors():
    """将所有记忆文件索引到Chroma"""
    col = init_vector_store()
    if not col:
        return 0
    
    ws = '.'
    docs = []
    ids = []
    metadatas = []
    idx = 0
    
    for root, dirs, files in os.walk(ws):
        # 跳过大文件和归档
        if 'archive' in root or 'node_modules' in root or '.git' in root:
            continue
        for fname in files:
            if not fname.endswith('.md'):
                continue
            fpath = os.path.join(root, fname)
            try:
                with open(fpath, encoding='utf-8') as f:
                    content = f.read()
            except:
                continue
            
            # 分段
            paragraphs = content.split('\n\n')
            for para in paragraphs:
                para = para.strip()
                if len(para) < 30 or len(para) > 2000:
                    continue
                docs.append(para[:800])
                ids.append(f'doc_{idx}')
                metadatas.append({'source': fname, 'path': fpath})
                idx += 1
            
            # 批量添加避免内存爆
            if len(docs) >= 100:
                try:
                    col.add(documents=docs, ids=ids, metadatas=metadatas)
                except:
                    pass
                docs, ids, metadatas = [], [], []
    
    if docs:
        try:
            col.add(documents=docs, ids=ids, metadatas=metadatas)
        except:
            pass
    
    return idx


def search_vectors(query: str, limit: int = 5) -> List[Dict]:
    """语义搜索"""
    col = init_vector_store()
    if not col or col.count() == 0:
        return []
    
    try:
        results = col.query(query_texts=[query], n_results=limit)
        items = []
        if results and results['documents'] and results['documents'][0]:
            for i, doc in enumerate(results['documents'][0]):
                meta = results['metadatas'][0][i] if results.get('metadatas') else {}
                dist = results['distances'][0][i] if results.get('distances') else 0
                items.append({
                    'content': doc[:300],
                    'source': meta.get('source', ''),
                    'score': round(1 - min(dist, 1), 3),  # 转相似度
                })
        return items
    except Exception as e:
        print(f"Chroma search: {e}")
        return []


# ── 统一搜索: Chroma语义 + FTS5关键词 ──
def hybrid_search(query: str, limit: int = 5) -> List[Dict]:
    """混合搜索: 向量语义 + 关键词，取并集排序"""
    # 1. Chroma语义
    vec_results = search_vectors(query, limit)
    
    # 2. FTS5关键词（降级）
    from core.memory_fts import search_memories as fts_search
    fts_results = fts_search(query, limit)
    
    # 3. 合并去重
    seen = set()
    merged = []
    for r in vec_results:
        key = r['content'][:50]
        if key not in seen:
            seen.add(key)
            merged.append(r)
    for r in fts_results:
        key = r['content'][:50]
        if key not in seen:
            seen.add(key)
            merged.append(r)
    
    return merged[:limit]


if __name__ == '__main__':
    print("Initializing...")
    col = init_vector_store()
    if col:
        print(f"Collection ready, {col.count()} docs")
    else:
        print("Chroma not available, use FTS5 only")
    
    if col and col.count() == 0:
        print("Indexing files...")
        cnt = index_all_to_vectors()
        print(f"Indexed {cnt} paragraphs")
    
    # Test
    if col and col.count() > 0:
        results = search_vectors("止损 风险 仓位", 3)
        print(f"\nSemantic search: {len(results)} results")
        for r in results:
            print(f"  [{r['source']}] ({r['score']:.2f}) {r['content'][:80]}")
