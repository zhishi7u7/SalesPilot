"""嵌入模型封装：优先本地 bge-small-zh-v1.5（ModelScope 镜像下载），失败时优雅降级。

降级策略：embed_fn 返回 None，检索层自动切换为纯 BM25 关键词检索。
"""
from __future__ import annotations

import os
from pathlib import Path

from app import config

_model = None
_load_error: str | None = None


def _local_snapshot_path() -> Path | None:
    """本地已下载的 ModelScope 快照路径（存在则直接用，跳过每次启动的远程校验）。"""
    cache = Path(os.environ.get("MODELSCOPE_CACHE", config.BASE_DIR / "data" / "models"))
    snap = cache / "models" / config.EMBED_MODEL.replace("/", "--") / "snapshots" / "master"
    return snap if (snap / "config.json").exists() else None


def _load_local_model():
    """加载本地中文嵌入模型：优先复用本地快照，缺失时才从 ModelScope 拉取。"""
    global _model, _load_error
    if _model is not None or _load_error is not None:
        return _model
    try:
        os.environ.setdefault("MODELSCOPE_CACHE", str(config.BASE_DIR / "data" / "models"))
        # 限制线程数，降低内存与首字节开销（单机低并发场景足够）
        os.environ.setdefault("OMP_NUM_THREADS", "1")
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

        local = _local_snapshot_path()
        if local is not None:
            model_path = str(local)
            print(f"[embeddings] 复用本地模型快照: {model_path}")
        else:
            from modelscope.hub.snapshot_download import snapshot_download

            model_path = snapshot_download(config.EMBED_MODEL)

        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer(model_path)
        print(f"[embeddings] 本地模型加载成功: {config.EMBED_MODEL}")
    except Exception as e:  # noqa: BLE001
        _load_error = str(e)
        print(f"[embeddings] 本地模型不可用，降级为 BM25-only 检索: {e}")
        _model = None
    return _model


def embed_texts(texts: list[str]) -> list[list[float]] | None:
    """批量向量化；不可用时返回 None。"""
    if config.EMBED_PROVIDER == "none":
        return None
    model = _load_local_model()
    if model is None:
        return None
    vecs = model.encode(texts, normalize_embeddings=True)
    return [v.tolist() for v in vecs]


def embed_query(text: str) -> list[float] | None:
    """单条查询向量化；不可用时返回 None。"""
    vecs = embed_texts([text])
    return vecs[0] if vecs else None
