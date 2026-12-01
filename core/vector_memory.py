"""
向量语义记忆引擎 — TF-IDF + 余弦相似度
概念级关联: "光伏" 自动联想 [硅料,通威,新能源]
轻量替代 Chroma，零额外依赖
"""
import os, json, pickle, numpy as np
from typing import List, Dict
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

VECTOR_CACHE = './chroma_data'
os.makedirs(VECTOR_CACHE, exist_ok=True)

_vectorizer = None
_doc_vectors = None
_doc_metadata = []

def _get_vectorizer():
    global _vectorizer
    if _vectorizer is None:
        cache_path = os.path.join(VECTOR_CACHE, 'tfidf.pkl')
        if os.path.exists(cache_path):
            with open(cache_path, 'rb') as f:
                _vectorizer = pickle.load(f)
        else:
            # 中文分词优化: char_wb 级别
            _vectorizer = TfidfVectorizer(
                analyzer='char_wb', ngram_range=(2, 4),
                max_features=5000, max_df=0.8, min_df=2
            )
    return _vectorizer


def index_all_files():
    """索引所有工作区文档"""
    global _doc_vectors, _doc_metadata, _vectorizer
    
    ws = '.'
    docs = []
    meta = []
    
    for root, dirs, files in os.walk(ws):
        if 'archive' in root or 'node_modules' in root or '.git' in root:
            continue
        if 'chroma_data' in root:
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
            for para in content.split('\n\n'):
                para = para.strip()
                if len(para) < 30 or len(para) > 2000:
                    continue
                docs.append(para)
                meta.append({'source': fname, 'rel_path': os.path.relpath(fpath, ws)})
    
    vec = _get_vectorizer()
    _doc_vectors = vec.fit_transform(docs).toarray()
    _doc_metadata = meta
    
    # 缓存
    with open(os.path.join(VECTOR_CACHE, 'tfidf.pkl'), 'wb') as f:
        pickle.dump(vec, f)
    with open(os.path.join(VECTOR_CACHE, 'vectors.npy'), 'wb') as f:
        np.save(f, _doc_vectors)
    with open(os.path.join(VECTOR_CACHE, 'meta.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False)
    
    return len(docs)


def load_cache():
    """加载缓存的向量"""
    global _doc_vectors, _doc_metadata, _vectorizer
    
    vec_path = os.path.join(VECTOR_CACHE, 'vectors.npy')
    meta_path = os.path.join(VECTOR_CACHE, 'meta.json')
    
    if os.path.exists(vec_path) and os.path.exists(meta_path):
        _vectorizer = _get_vectorizer()
        _doc_vectors = np.load(vec_path)
        with open(meta_path, encoding='utf-8') as f:
            _doc_metadata = json.load(f)
        return True
    return False


def search_semantic(query: str, limit: int = 5) -> List[Dict]:
    """语义搜索 — TF-IDF + 余弦相似度"""
    global _doc_vectors, _doc_metadata
    
    if _doc_vectors is None:
        if not load_cache():
            index_all_files()
    
    if _doc_vectors is None or _doc_vectors.shape[0] == 0:
        return []
    
    vec = _get_vectorizer()
    query_vec = vec.transform([query])
    similarities = cosine_similarity(query_vec, _doc_vectors)[0]
    
    # Top-K
    top_indices = np.argsort(similarities)[::-1][:limit]
    
    results = []
    for idx in top_indices:
        if similarities[idx] < 0.05:  # 过滤完全不相关的
            continue
        meta = _doc_metadata[idx] if idx < len(_doc_metadata) else {}
        results.append({
            'content': '...',
            'source': meta.get('source', ''),
            'score': round(float(similarities[idx]), 3),
        })
    
    return results


def hybrid_search(query: str, limit: int = 5) -> List[Dict]:
    """混合搜索: 向量语义 + FTS5关键词"""
    # 1. 语义
    vec_results = search_semantic(query, limit)
    
    # 2. FTS5
    try:
        from core.memory_fts import search_memories as fts_search
        fts_results = fts_search(query, limit)
    except:
        fts_results = []
    
    # 合并
    seen = set()
    merged = []
    for r in vec_results:
        key = r['source']
        if key not in seen:
            seen.add(key)
            merged.append(r)
    for r in fts_results:
        key = r['source']
        if key not in seen:
            seen.add(key)
            merged.append(r)
    
    return merged[:limit]


def get_relevant_context_semantic(question: str, limit: int = 5) -> str:
    """获取语义相关的记忆上下文"""
    results = hybrid_search(question, limit)
    if not results:
        return ''
    parts = []
    for r in results:
        parts.append(f"[{r['source']}] (sim:{r['score']:.2f})")
    return '\n'.join(parts)


if __name__ == '__main__':
    print("Indexing...")
    cnt = index_all_files()
    print(f"Indexed {cnt} paragraphs")
    
    print("\nSearch: '止损 仓位 风险'")
    r = search_semantic("止损 仓位 风险", 5)
    for item in r:
        print(f"  [{item['source']}] {item['score']:.3f}")
    
    print("\nSearch: '均线粘合 涨停 突破'")
    r2 = search_semantic("均线粘合 涨停 突破", 3)
    for item in r2:
        print(f"  [{item['source']}] {item['score']:.3f}")
