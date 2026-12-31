"""资料集管理：上传文件的落盘、解析、入库、检索器缓存，以及入库后的资料管理。

目录结构
--------
data/uploads/
└── <doc_id>/
    ├── meta.json                # 该资料集的元信息（每份独立，避免并发写竞态）
    ├── source<ext>              # 原始文件（保留，便于追溯与重新解析）
    └── parsed.txt               # 解析后的纯文本

每个资料集对应一个独立的 Chroma 集合 `up_<doc_id>`，检索时与内置知识库完全隔离。

能力划分
--------
查：list_docsets / get_docset / docset_detail
增：ingest
改：rename_docset（改名，同步集合内 source 元数据） / reindex_docset（用原始文件重新入库）
删：delete_docset / clear_docsets
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path

from app import config
from app.docparse import ParseError, parse_bytes
from app.rag import ScopedRetriever, _pseudo_embedding, chunk_text, embed_texts

UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR") or (Path(config.DATA_DIR) / "uploads"))
_MIGRATED = False

# doc_id -> ScopedRetriever 缓存（进程内复用，避免每次提问重建 BM25）
_RETRIEVERS: dict[str, ScopedRetriever] = {}

# 详情接口的默认返回上限：防止几十万字的大文件把响应撑爆
DETAIL_TEXT_LIMIT = 20000
DETAIL_CHUNK_LIMIT = 200

# 资料归属范围
#   temp    —— 临时资料，服务重启即清除。生命周期与"本次运行"绑定，可预期
#   persist —— 长期资料，落盘与登记表都保留，重启后仍在
SCOPES = ("temp", "persist")
DEFAULT_SCOPE = "persist"


# ---------------- 登记表 ----------------

def _norm_meta(meta: dict) -> dict:
    """补齐旧登记表缺失的字段。

    早期版本的资料没有 scope，一律按长期处理——升级不能让用户已有的资料被当成临时清掉。
    """
    return {**meta, "scope": meta.get("scope") or DEFAULT_SCOPE}


def _write_meta_file(path: Path, meta: dict) -> None:
    """原子写单份 meta.json：先写临时文件再 os.replace，避免半截 JSON。"""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _migrate_legacy_registry() -> None:
    """把旧版单文件 registry.json 一次迁移为每份资料独立 meta.json。"""
    global _MIGRATED
    if _MIGRATED:
        return
    _MIGRATED = True
    legacy = UPLOAD_DIR / "registry.json"
    if not legacy.exists():
        return
    try:
        reg = json.loads(legacy.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return
    for doc_id, meta in reg.items():
        mf = _meta_file(doc_id)
        if not mf.exists():
            mf.parent.mkdir(parents=True, exist_ok=True)
            _write_meta_file(mf, _norm_meta(meta))
    try:
        legacy.rename(UPLOAD_DIR / "registry.json.migrated")
    except OSError:
        pass


def _meta_file(doc_id: str) -> Path:
    return UPLOAD_DIR / doc_id / "meta.json"


def _load_registry() -> dict:
    """汇总所有资料集的元信息（兼容旧版 registry.json 自动迁移）。"""
    _migrate_legacy_registry()
    if not UPLOAD_DIR.exists():
        return {}
    out = {}
    for mf in UPLOAD_DIR.glob("*/meta.json"):
        try:
            out[mf.parent.name] = _norm_meta(json.loads(mf.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            continue
    return out


def _save_meta(doc_id: str, meta: dict) -> None:
    """只写单份资料的元信息，其它资料的并发写入互不干扰。"""
    mf = _meta_file(doc_id)
    mf.parent.mkdir(parents=True, exist_ok=True)
    _write_meta_file(mf, _norm_meta(meta))


def _delete_meta(doc_id: str) -> None:
    """删除单份资料的元信息（含旧版 registry.json 中的残留条目）。"""
    _meta_file(doc_id).unlink(missing_ok=True)
    legacy = UPLOAD_DIR / "registry.json"
    if not legacy.exists():
        return
    try:
        reg = json.loads(legacy.read_text(encoding="utf-8"))
        if doc_id in reg:
            reg.pop(doc_id)
            tmp = legacy.with_name(legacy.name + ".tmp")
            tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, legacy)
    except (json.JSONDecodeError, OSError):
        pass


def list_docsets(scope: str | None = None) -> list[dict]:
    """列出资料集（按上传时间倒序）。scope 非空时只返回该归属的资料。"""
    reg = _load_registry()
    items = []
    for doc_id, meta in reg.items():
        if not (UPLOAD_DIR / doc_id).exists():     # 目录被手工删掉了
            continue
        m = {"doc_id": doc_id, **_norm_meta(meta)}
        if scope and m["scope"] != scope:
            continue
        items.append(m)
    return sorted(items, key=lambda x: x.get("created_at", 0), reverse=True)


def get_docset(doc_id: str) -> dict | None:
    meta = _load_registry().get(doc_id)
    if not meta or not (UPLOAD_DIR / doc_id).exists():
        return None
    return {"doc_id": doc_id, **_norm_meta(meta)}


def _safe_name(name: str) -> str:
    """只保留文件名本体，防目录穿越。"""
    base = Path(name).name
    return re.sub(r"[^\w\u4e00-\u9fff.\-（）()【】 ]", "_", base)[:120] or "document"


def _source_file(doc_id: str) -> Path | None:
    """取资料集落盘的原始文件。"""
    folder = UPLOAD_DIR / doc_id
    if not folder.exists():
        return None
    return next((p for p in sorted(folder.glob("source*")) if p.is_file()), None)


# ---------------- 入库 ----------------

def _index_text(doc_id: str, display: str, text: str) -> int:
    """把解析后的文本切块写入 `up_<doc_id>` 集合，返回切块数。

    ingest 与 reindex_docset 共用：先清空集合再写入，避免残留块导致重复命中。
    """
    chunks = [c for c in chunk_text(text) if c.strip()]
    retriever = ScopedRetriever(f"up_{doc_id}", label=display)
    collection = retriever.collection

    existing = collection.get()
    if existing and existing["ids"]:
        collection.delete(ids=existing["ids"])

    ids = [f"{display}#{i}" for i in range(len(chunks))]
    metas = [{"source": display, "chunk_index": i} for i in range(len(chunks))]
    embeddings = embed_texts(chunks)
    if embeddings is None:
        embeddings = [_pseudo_embedding(c) for c in chunks]

    batch = 64
    for i in range(0, len(chunks), batch):
        collection.add(
            ids=ids[i:i + batch],
            documents=chunks[i:i + batch],
            metadatas=metas[i:i + batch],
            embeddings=embeddings[i:i + batch],
        )

    retriever.reload()
    _RETRIEVERS[doc_id] = retriever
    return len(chunks)


def _write_meta(doc_id: str, display: str, text: str, chunks: int,
                created_at: float | None = None, scope: str = DEFAULT_SCOPE,
                uploaded_by: str = "", uploaded_by_name: str = "") -> dict:
    ts = created_at or time.time()
    meta = {
        "name": display,
        "scope": scope if scope in SCOPES else DEFAULT_SCOPE,
        "collection": f"up_{doc_id}",
        "chars": len(text),
        "chunks": chunks,
        "created_at": ts,
        "created_text": time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)),
        "uploaded_by": uploaded_by or "",
        "uploaded_by_name": uploaded_by_name or "",
    }
    _save_meta(doc_id, meta)
    return meta


def ingest(filename: str, data: bytes, scope: str = DEFAULT_SCOPE,
           uploaded_by: str = "", uploaded_by_name: str = "") -> dict:
    """解析并入库一个上传文件，返回资料集元信息。解析失败抛 ParseError。"""
    text = parse_bytes(filename, data)          # 失败会抛 ParseError，调用方转成 400
    doc_id = uuid.uuid4().hex[:12]
    display = _safe_name(filename)
    folder = UPLOAD_DIR / doc_id
    folder.mkdir(parents=True, exist_ok=True)

    # 原始文件必须带扩展名：重新入库时靠它决定用哪个解析器，
    # 上传名没带扩展名（parse_bytes 靠内容嗅探救回来了）就退回原始文件名的后缀。
    suffix = Path(display).suffix.lower() or Path(filename).suffix.lower()
    (folder / f"source{suffix}").write_bytes(data)
    (folder / "parsed.txt").write_text(text, encoding="utf-8")

    chunks = _index_text(doc_id, display, text)
    meta = _write_meta(doc_id, display, text, chunks, scope=scope,
                       uploaded_by=uploaded_by, uploaded_by_name=uploaded_by_name)
    return {"doc_id": doc_id, **meta}


def reindex_docset(doc_id: str) -> dict:
    """用落盘的原始文件重新解析并重建索引。文件丢失或解析失败抛 ParseError。"""
    meta = get_docset(doc_id)
    if not meta:
        raise ParseError("资料不存在")

    src = _source_file(doc_id)
    if src is None:
        raise ParseError("找不到这份资料的原始文件，无法重新入库")

    text = parse_bytes(src.name, src.read_bytes())
    (UPLOAD_DIR / doc_id / "parsed.txt").write_text(text, encoding="utf-8")
    chunks = _index_text(doc_id, meta["name"], text)
    # 保留原上传时间与归属，只刷新字数与切块数
    meta = _write_meta(doc_id, meta["name"], text, chunks,
                       created_at=meta.get("created_at"), scope=meta["scope"],
                       uploaded_by=meta.get("uploaded_by", ""), uploaded_by_name=meta.get("uploaded_by_name", ""))
    return {"doc_id": doc_id, **meta}


def rename_docset(doc_id: str, new_name: str) -> dict:
    """给资料改展示名。名称非法或资料不存在时抛 ValueError。"""
    meta = get_docset(doc_id)
    if not meta:
        raise ValueError("资料不存在")

    raw = (new_name or "").strip()
    if not raw:
        raise ValueError("名称不能为空")
    if len(raw) > 120:
        raise ValueError("名称不能超过 120 个字符")

    display = _safe_name(raw)
    if display == meta["name"]:
        return {"doc_id": doc_id, **meta}

    # 同步集合内每个切块的 source 元数据：否则检索结果里显示的仍是旧名。
    # 切块 id 里嵌着旧名，但它是内部标识（检索结果展示走 metadata.source），不必重建。
    retriever = get_retriever(doc_id)
    if retriever is not None:
        ids = list(retriever._ids)
        if ids:
            metas = [{"source": display, "chunk_index": m.get("chunk_index", i)}
                     for i, m in enumerate(retriever._metas)]
            retriever.collection.update(ids=ids, metadatas=metas)
        retriever.label = display
        retriever.reload()          # 同步内存里的 _metas，让 keyword_search 立刻返回新名

    meta["name"] = display
    _save_meta(doc_id, meta)
    return {"doc_id": doc_id, **meta}


def delete_docset(doc_id: str) -> bool:
    """删除资料集：集合、文件、登记表一并清理。"""
    meta = get_docset(doc_id)
    if not meta:
        return False
    import shutil

    try:
        from app.rag import _chroma  # 复用同一个 client
        client = _chroma
        if client is not None:
            client.delete_collection(meta["collection"])
    except Exception as e:  # noqa: BLE001
        print(f"[docsets] 删除集合失败（忽略）: {e}")
    shutil.rmtree(UPLOAD_DIR / doc_id, ignore_errors=True)
    _delete_meta(doc_id)
    _RETRIEVERS.pop(doc_id, None)
    return True


def clear_docsets(scope: str | None = None) -> int:
    """清空资料集（scope 非空时只清该组），返回成功删除的数量。"""
    n = 0
    for item in list_docsets(scope=scope):
        if delete_docset(item["doc_id"]):
            n += 1
    return n


def set_scope(doc_id: str, scope: str) -> dict:
    """切换资料的临时 / 长期归属。只改登记表，切块与文件都不动。"""
    if scope not in SCOPES:
        raise ValueError("归属只能是 temp（临时）或 persist（长期）")
    meta = get_docset(doc_id)
    if not meta:
        raise ValueError("资料不存在")
    meta["scope"] = scope
    _save_meta(doc_id, meta)
    return meta


def _ensure_chroma() -> None:
    """确保 Chroma 客户端已初始化。

    启动期清理临时资料时 _chroma 还是 None，delete_docset 会跳过删集合，
    只在磁盘上留下孤儿集合。这里先摸一下，把客户端拉起来。
    """
    try:
        from app.rag import get_collection
        get_collection()
    except Exception as e:  # noqa: BLE001
        print(f"[docsets] Chroma 初始化失败，临时资料将只清理磁盘文件: {e}")


def purge_temp() -> int:
    """清除全部临时资料，返回清理数量。服务启动时调用。

    临时资料的生命周期就是「本次运行」——比设 TTL 简单，也比"会话结束就删"可预期：
    用户只需要记住一条规则「服务重启，临时资料清空」。
    """
    pending = list_docsets(scope="temp")
    if not pending:
        return 0
    _ensure_chroma()
    n = 0
    for item in pending:
        if delete_docset(item["doc_id"]):
            n += 1
            print(f"[docsets] 启动清理临时资料：{item['name']}")
    print(f"[docsets] 共清理 {n} 份临时资料")
    return n


# ---------------- 详情 ----------------

def docset_detail(doc_id: str,
                  text_limit: int = DETAIL_TEXT_LIMIT,
                  chunk_limit: int = DETAIL_CHUNK_LIMIT) -> dict | None:
    """资料详情：元信息 + 解析全文（截断）+ 切块明细。

    切块明细是检索的最小单位，把它暴露出来才能回答"为什么这个问题没检索到"。
    """
    meta = get_docset(doc_id)
    if not meta:
        return None

    folder = UPLOAD_DIR / doc_id
    parsed = folder / "parsed.txt"
    text = parsed.read_text(encoding="utf-8") if parsed.exists() else ""
    src = _source_file(doc_id)

    retriever = get_retriever(doc_id)
    docs = list(retriever._docs) if retriever is not None else []
    chunks = [{"index": i, "chars": len(d), "text": d} for i, d in enumerate(docs[:chunk_limit])]

    return {
        "doc_id": doc_id,
        **meta,
        "text": text[:text_limit],
        "text_total": len(text),
        "text_truncated": len(text) > text_limit,
        "source_file": src.name if src else "",
        "source_bytes": src.stat().st_size if src else 0,
        "chunk_list": chunks,
        "chunk_total": len(docs),
        "avg_chunk_chars": round(sum(len(d) for d in docs) / len(docs)) if docs else 0,
    }


def get_retriever(doc_id: str | None) -> ScopedRetriever | None:
    """取资料集检索器；不存在返回 None。"""
    if not doc_id:
        return None
    if doc_id in _RETRIEVERS:
        return _RETRIEVERS[doc_id]
    meta = get_docset(doc_id)
    if not meta:
        return None
    r = ScopedRetriever(meta["collection"], label=meta["name"])
    r.reload()
    _RETRIEVERS[doc_id] = r
    return r
