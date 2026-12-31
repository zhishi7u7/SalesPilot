"""RAG 核心模块：文档解析 → 切块 → 向量入库(ChromaDB) → 混合检索(向量+BM25) → RRF 融合。

对应项目文档「核心组件搭建」章节：
- 文档解析：支持 .md / .txt / .pdf
- 混合检索：稠密向量（语义）+ 稀疏关键词（BM25，jieba 分词）
- RRF 融合：reciprocal_rank_fusion
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from pathlib import Path

import chromadb

from app import config
from app.chunker import chunk_text  # 结构化切块（见 app/chunker.py）
from app.embeddings import embed_query, embed_texts

# ---------------- 文档解析 ----------------


def parse_document(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".md", ".txt"):
        return path.read_text(encoding="utf-8", errors="ignore")
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        return "\n".join((p.extract_text() or "") for p in reader.pages)
    raise ValueError(f"不支持的文档类型: {path.name}")


# ---------------- 切块 ----------------
#
# 切块逻辑已迁到 app/chunker.py：按文档形态（问答 / 标题结构 / 表格 / 段落）路由策略，
# 并给每块补上标题面包屑。这里只做转发，保持 `from app.rag import chunk_text` 的老调用方可用。
# 旧实现（固定 400 字 + 80 字重叠）实测 84% 的块拿不到标题上下文、23% 的语料被 overlap 重复，
# 细节与实测数据见 chunker.py 顶部说明。


# ---------------- BM25（稀疏关键词检索，纯 Python 实现） ----------------

_STOP = set("的了是在和有我你他她它这那个为与及或等对到从被把让给但都也就还很最更比啊吗呢吧一不没有无怎么什么如何哪些哪个多少")

_token_pattern = re.compile(r"[A-Za-z0-9.\-_]+|[一-鿿]")


def tokenize(text: str) -> list[str]:
    """中英混合轻量分词：英文/数字按词，中文按 bigram + 单字，去停用词。"""
    tokens = []
    for m in _token_pattern.finditer(text.lower()):
        t = m.group(0)
        if re.fullmatch(r"[一-鿿]", t):
            tokens.append(t)
        elif t not in _STOP and len(t) > 1:
            tokens.append(t)
    # 中文 bigram 增强匹配
    chars = [c for c in text if "一" <= c <= "鿿"]
    tokens.extend("".join(chars[i : i + 2]) for i in range(len(chars) - 1))
    return tokens


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.doc_tokens = [tokenize(d) for d in docs]
        self.doc_len = [len(t) for t in self.doc_tokens]
        self.avgdl = sum(self.doc_len) / max(len(self.doc_len), 1)
        self.df: Counter = Counter()
        for tokens in self.doc_tokens:
            for t in set(tokens):
                self.df[t] += 1
        self.N = len(docs)

    def _idf(self, term: str) -> float:
        n = self.df.get(term, 0)
        return math.log(1 + (self.N - n + 0.5) / (n + 0.5))

    def score(self, query: str, idx: int) -> float:
        q_tokens = tokenize(query)
        tf = Counter(self.doc_tokens[idx])
        dl = self.doc_len[idx] or 1
        s = 0.0
        for t in q_tokens:
            f = tf.get(t, 0)
            if f == 0:
                continue
            s += self._idf(t) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1)))
        return s

    def search(self, query: str, top_k: int = 5) -> list[int]:
        scored = [(self.score(query, i), i) for i in range(self.N)]
        scored.sort(reverse=True)
        return [i for s, i in scored[:top_k] if s > 0]


# ---------------- ChromaDB 向量库 ----------------

_chroma = None
_bm25_index: BM25 | None = None
_bm25_ids: list[str] = []


def reset_runtime() -> None:
    """清空进程内 BM25 缓存（切换车型包后调用；Chroma 集合名由 config.COLLECTION_NAME 决定）。"""
    global _bm25_index, _bm25_ids
    _bm25_index = None
    _bm25_ids = []


def get_collection():
    global _chroma
    if _chroma is None:
        Path(config.CHROMA_DIR).mkdir(parents=True, exist_ok=True)
        _chroma = chromadb.PersistentClient(path=config.CHROMA_DIR)
    return _chroma.get_or_create_collection(
        name=config.COLLECTION_NAME, metadata={"hnsw:space": "cosine"}
    )


def _reset_collection():
    """删除并重建集合（用于建索引前的全量重建，避免维度不一致）。"""
    global _chroma, _bm25_index, _bm25_ids
    if _chroma is None:
        Path(config.CHROMA_DIR).mkdir(parents=True, exist_ok=True)
        _chroma = chromadb.PersistentClient(path=config.CHROMA_DIR)
    try:
        _chroma.delete_collection(config.COLLECTION_NAME)
    except Exception:  # noqa: BLE001
        pass
    _bm25_index, _bm25_ids = None, []
    return _chroma.get_or_create_collection(
        name=config.COLLECTION_NAME, metadata={"hnsw:space": "cosine"}
    )


def get_web_cache_collection():
    global _chroma
    if _chroma is None:
        Path(config.CHROMA_DIR).mkdir(parents=True, exist_ok=True)
        _chroma = chromadb.PersistentClient(path=config.CHROMA_DIR)
    return _chroma.get_or_create_collection(
        name=config.WEB_CACHE_COLLECTION, metadata={"hnsw:space": "cosine"}
    )


def _pseudo_embedding(text: str, dim: int = 256) -> list[float]:
    """无本地模型时的确定性哈希向量：仅用于让 ChromaDB 正常入库，
    查询端 embed_query 返回 None 后检索自动走 BM25，不会用到该向量。"""
    vec = [0.0] * dim
    for tok in set(tokenize(text)):
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        vec[h % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _doc_id(source: str, idx: int, text: str) -> str:
    return hashlib.md5(f"{source}::{idx}::{text[:64]}".encode()).hexdigest()


def build_index(knowledge_dir: str | Path | None = None) -> dict:
    """扫描知识库目录，解析 → 切块 → 向量化入库。返回统计信息。"""
    global _bm25_index
    knowledge_dir = Path(knowledge_dir or config.KNOWLEDGE_DIR)
    files = sorted(p for p in knowledge_dir.rglob("*") if p.suffix.lower() in (".md", ".txt", ".pdf"))
    if not files:
        raise FileNotFoundError(f"知识库目录为空: {knowledge_dir}")

    collection = _reset_collection()
    all_ids, all_texts, all_metas = [], [], []
    for f in files:
        try:
            text = parse_document(f)
        except Exception as e:  # noqa: BLE001
            print(f"[rag] 解析失败 {f.name}: {e}")
            continue
        for i, chunk in enumerate(chunk_text(text)):
            all_ids.append(_doc_id(f.name, i, chunk))
            all_texts.append(chunk)
            all_metas.append({"source": f.name, "chunk_index": i})

    embeddings = embed_texts(all_texts)  # None 时降级为仅关键词检索
    if embeddings is None:
        embeddings = [_pseudo_embedding(t) for t in all_texts]

    batch = 64
    for i in range(0, len(all_ids), batch):
        kwargs = dict(
            ids=all_ids[i : i + batch],
            documents=all_texts[i : i + batch],
            metadatas=all_metas[i : i + batch],
        )
        if embeddings:
            kwargs["embeddings"] = embeddings[i : i + batch]
        collection.add(**kwargs)

    _bm25_index = None  # 触发重建
    _ensure_bm25()
    return {"files": len(files), "chunks": len(all_ids), "vector": embeddings is not None}


def _ensure_bm25():
    global _bm25_index, _bm25_ids
    if _bm25_index is not None:
        return
    collection = get_collection()
    data = collection.get(include=["documents"])
    _bm25_ids = data["ids"]
    _bm25_index = BM25(data["documents"] or [""])


# ---------------- 混合检索 ----------------


def vector_search(query: str, top_k: int = 5) -> list[dict]:
    qv = embed_query(query)
    if qv is None:
        return []
    collection = get_collection()
    res = collection.query(query_embeddings=[qv], n_results=top_k, include=["documents", "metadatas", "distances"])
    out = []
    for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0], strict=False):
        out.append({"id": meta.get("source", "") + f"#{meta.get('chunk_index', 0)}", "text": doc, "score": 1 - dist})
    return out


def keyword_search(query: str, top_k: int = 5) -> list[dict]:
    """BM25 关键词检索（对应文档中的 Elasticsearch/BGE 稀疏向量通道）。"""
    _ensure_bm25()
    collection = get_collection()
    data = collection.get(include=["documents", "metadatas"])
    idxs = _bm25_index.search(query, top_k=top_k)
    out = []
    for i in idxs:
        meta = data["metadatas"][i]
        out.append({
            "id": meta.get("source", "") + f"#{meta.get('chunk_index', 0)}",
            "text": data["documents"][i],
            "score": _bm25_index.score(query, i),
        })
    return out


def reciprocal_rank_fusion(vector_results: list[dict], keyword_results: list[dict], k: int = 60) -> list[dict]:
    """RRF 融合两路召回结果。"""
    score_map: dict[str, float] = {}
    all_results: dict[str, dict] = {}
    for rank, item in enumerate(vector_results):
        doc_id = item.get("id") or item.get("text", "")[:64]
        score_map[doc_id] = score_map.get(doc_id, 0) + 1.0 / (k + rank + 1)
        all_results[doc_id] = item
    for rank, item in enumerate(keyword_results):
        doc_id = item.get("id") or item.get("text", "")[:64]
        score_map[doc_id] = score_map.get(doc_id, 0) + 1.0 / (k + rank + 1)
        all_results[doc_id] = item
    sorted_ids = sorted(score_map, key=score_map.get, reverse=True)
    results = []
    for doc_id in sorted_ids:
        item = dict(all_results[doc_id])
        item["rrf_score"] = score_map[doc_id]
        results.append(item)
    return results


def hybrid_search(query: str, top_k: int = 5) -> list[dict]:
    """混合检索：向量检索（语义）+ 关键词检索（精确），RRF 融合。"""
    vector_results = vector_search(query, top_k=top_k * 2)
    keyword_results = keyword_search(query, top_k=top_k * 2)
    if not vector_results:  # 向量通道降级时直接用关键词结果
        return keyword_results[:top_k]
    fused = reciprocal_rank_fusion(vector_results, keyword_results)
    return fused[:top_k]


def _title_from_text(text: str) -> str:
    """切块首行的【标题面包屑】解析为 title_path；没有则为空。"""
    m = re.match(r"^【([^】]+)】", (text or "").strip())
    return m.group(1) if m else ""


def search_evidence(query: str, top_k: int = 5, retriever: "ScopedRetriever | None" = None,
                    max_chars: int = 600) -> list[dict]:
    """结构化检索：返回带来源/标题/得分/原文的证据列表（供 Agent 工具层与护栏使用）。

    与 rag() 的区别：不拼成一段文本，而是保留 chunk 级结构，便于：
    - 给每条证据分配 [S#] 编号、做引用覆盖与数字溯源；
    - 跨查询去重、按 token 预算裁剪；
    - 在 trace 中记录检索到了哪些来源。
    """
    if retriever is not None:
        results = retriever.hybrid_search(query, top_k=top_k)
    else:
        results = hybrid_search(query, top_k=top_k)
    out = []
    for r in results:
        rid = str(r.get("id", ""))
        source, _, idx = rid.partition("#")
        text = (r.get("text") or "").strip()
        if len(text) > max_chars:
            text = text[:max_chars] + "…"
        out.append({
            "chunk_id": rid,
            "source": source,
            "title_path": _title_from_text(text),
            "chunk_index": int(idx) if idx.isdigit() else 0,
            "score": round(float(r.get("rrf_score", r.get("score", 0.0))), 4),
            "text": text,
        })
    return out


def rag(query: str, top_k: int = 5, retriever: "ScopedRetriever | None" = None) -> str:
    """对外暴露的 RAG 工具函数：返回拼接好的参考文本。

    传入 retriever 时只在该资料集范围内检索（用于"基于上传资料问答"）。
    """
    if retriever is not None:
        return retriever.rag(query, top_k=top_k)
    results = hybrid_search(query, top_k=top_k)
    if not results:
        return "（本地知识库未检索到相关内容）"
    parts = []
    for i, r in enumerate(results, 1):
        source = r.get("id", "未知来源")
        parts.append(f"[资料{i}｜{source}]\n{r['text']}")
    return "\n\n".join(parts)


# ---------------- 独立资料集检索器（上传资料专用） ----------------

class ScopedRetriever:
    """针对某一个资料集的检索器：独立 Chroma 集合 + 独立 BM25 索引。

    为什么不做成全局索引加过滤：BM25 是内存倒排，若在全量索引上做元数据过滤，
    top-k 会被其他资料集的结果占位，检索范围无法真正隔离。上传资料要求"只依据这份文件回答",
    所以要独立建索引。
    """

    def __init__(self, collection_name: str, label: str = ""):
        self.collection_name = collection_name
        self.label = label
        self._ids: list[str] = []
        self._docs: list[str] = []
        self._metas: list[dict] = []
        self._bm25: BM25 | None = None

    @property
    def collection(self):
        global _chroma
        if _chroma is None:
            Path(config.CHROMA_DIR).mkdir(parents=True, exist_ok=True)
            _chroma = chromadb.PersistentClient(path=config.CHROMA_DIR)
        return _chroma.get_or_create_collection(
            name=self.collection_name, metadata={"hnsw:space": "cosine"}
        )

    def reload(self) -> int:
        """从集合重新加载文本并重建 BM25。返回切块数。"""
        data = self.collection.get(include=["documents", "metadatas"])
        self._ids = data["ids"]
        self._docs = data["documents"] or [""]
        self._metas = data["metadatas"] or [{}]
        self._bm25 = BM25(self._docs) if self._docs else None
        return len(self._ids)

    def keyword_search(self, query: str, top_k: int = 5) -> list[dict]:
        if self._bm25 is None:
            self.reload()
        if not self._bm25 or self._bm25.N == 0:
            return []
        out = []
        for i in self._bm25.search(query, top_k=top_k):
            meta = self._metas[i] if i < len(self._metas) else {}
            out.append({
                "id": meta.get("source", self.label) + f"#{meta.get('chunk_index', 0)}",
                "text": self._docs[i],
                "score": self._bm25.score(query, i),
            })
        return out

    def vector_search(self, query: str, top_k: int = 5) -> list[dict]:
        qv = embed_query(query)
        if qv is None:
            return []
        res = self.collection.query(query_embeddings=[qv], n_results=top_k,
                                    include=["documents", "metadatas", "distances"])
        out = []
        for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0], strict=False):
            out.append({"id": meta.get("source", self.label) + f"#{meta.get('chunk_index', 0)}",
                        "text": doc, "score": 1 - dist})
        return out

    def hybrid_search(self, query: str, top_k: int = 5) -> list[dict]:
        vec = self.vector_search(query, top_k=top_k * 2)
        kw = self.keyword_search(query, top_k=top_k * 2)
        if not vec:
            return kw[:top_k]
        return reciprocal_rank_fusion(vec, kw)[:top_k]

    def rag(self, query: str, top_k: int = 5) -> str:
        results = self.hybrid_search(query, top_k=top_k)
        if not results:
            return (f"（上传资料《{self.label}》中未检索到相关内容）")
        parts = []
        for i, r in enumerate(results, 1):
            parts.append(f"[资料{i}｜{r.get('id', self.label)}]\n{r['text']}")
        return "\n\n".join(parts)
