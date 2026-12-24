"""网络检索模块：Serper API 抓取全网信息 + ChromaDB 缓存复用。

对应项目文档「网络检索模块」：
1. Serper API 获取网页原始数据 → 自定义规则清洗去噪
2. 清洗后的摘要存入 ChromaDB 临时向量缓存，命中直接复用（省 API 费用）
3. 未配置 SERPER_API_KEY 时优雅降级，返回提示而非报错
"""
from __future__ import annotations

import hashlib
import re

import requests

from app import config
from app.embeddings import embed_query, embed_texts
from app.rag import get_web_cache_collection


def _cache_key(query: str) -> str:
    return hashlib.md5(query.strip().lower().encode()).hexdigest()


def _clean(text: str) -> str:
    """网页文本去噪：去广告话术、多余空白。"""
    text = re.sub(r"(点击查看|阅读原文|关注我们|扫码|免责声明|版权声明)[^\n]*", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _search_cache(query: str) -> str | None:
    collection = get_web_cache_collection()
    try:
        qv = embed_query(query)
        if qv is not None:
            res = collection.query(query_embeddings=[qv], n_results=1, include=["documents", "distances"])
            if res["documents"][0] and res["distances"][0][0] < 0.15:
                return res["documents"][0][0]
        else:
            res = collection.get(ids=[_cache_key(query)], include=["documents"])
            if res["documents"]:
                return res["documents"][0]
    except Exception:  # noqa: BLE001
        return None
    return None


def _write_cache(query: str, content: str):
    collection = get_web_cache_collection()
    try:
        doc_id = _cache_key(query)
        kwargs = dict(ids=[doc_id], documents=[content], metadatas=[{"query": query}])
        qv = embed_texts([content])
        if qv:
            kwargs["embeddings"] = qv
        collection.upsert(**kwargs)
    except Exception as e:  # noqa: BLE001
        print(f"[websearch] 缓存写入失败: {e}")


def serper_search(query: str, num: int = 5) -> list[dict]:
    """调用 Serper API 抓取 Google 搜索结果。"""
    resp = requests.post(
        "https://google.serper.dev/search",
        headers={"X-API-KEY": config.SERPER_API_KEY, "Content-Type": "application/json"},
        json={"q": query, "gl": "cn", "hl": "zh-cn", "num": num},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    results = []
    for item in data.get("organic", [])[:num]:
        results.append({
            "title": item.get("title", ""),
            "snippet": _clean(item.get("snippet", "")),
            "link": item.get("link", ""),
        })
    if data.get("answerBox"):
        box = data["answerBox"]
        results.insert(0, {
            "title": box.get("title", "直接答案"),
            "snippet": _clean(box.get("answer") or box.get("snippet", "")),
            "link": box.get("link", ""),
        })
    return results


def web_search_answer(query: str) -> str:
    """对外暴露的网络搜索工具：先查缓存，未命中走 Serper，结果写回缓存。"""
    cached = _search_cache(query)
    if cached:
        return f"（缓存命中）\n{cached}"

    if not config.SERPER_API_KEY:
        return (
            "（网络搜索未启用：未配置 SERPER_API_KEY。"
            "请在 .env 中配置后重启服务即可开启实时联网检索。）"
        )

    try:
        results = serper_search(query)
    except Exception as e:  # noqa: BLE001
        return f"（网络搜索失败: {e}）"

    if not results:
        return "（未搜索到相关结果）"

    parts = [f"[{i}] {r['title']}\n{r['snippet']}\n来源: {r['link']}" for i, r in enumerate(results, 1)]
    content = "\n\n".join(parts)
    _write_cache(query, content)
    return content
