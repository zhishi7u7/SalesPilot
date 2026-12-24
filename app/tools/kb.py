"""kb_search 工具：结构化证据检索 + 请求级证据账本（EvidenceStore）。

Anthropic 工具写作原则：
- 返回高信号、token 高效的上下文（单块截断、跨查询去重、总条数上限）；
- 证据带稳定编号 [S#]，下游生成、护栏、评测共用同一套编号；
- 工具描述写清何时用、何时不用、返回什么。
"""
from __future__ import annotations

from app.rag import search_evidence

KB_TOOL = {
    "type": "function",
    "function": {
        "name": "kb_search",
        "description": (
            "检索本地官方知识库（产品手册、参数表、配置价格、质保政策、常见问题、竞品话术）。"
            "适用于本品牌车型的参数、功能、服务、政策等事实性问题。"
            "返回带编号 [S1][S2]... 的证据片段；回答时必须引用对应编号。"
            "最多传 3 个检索问句：第一个用用户原问题，其余为拆解或延伸问句；不要用它做价格计算。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "1-3 个检索问句，第一个是用户原问题，其余为拆解或延伸问句",
                }
            },
            "required": ["queries"],
        },
    },
}


class EvidenceStore:
    """一次请求内的证据账本：跨多次检索去重、编号、限额。"""

    def __init__(self, retriever=None, max_total: int = 12, max_chars: int = 600,
                 per_query_top_k: int = 5):
        self.retriever = retriever
        self.max_total = max_total
        self.max_chars = max_chars
        self.per_query_top_k = per_query_top_k
        self.items: list[dict] = []
        self._by_chunk: dict[str, dict] = {}

    def search(self, queries: list[str], top_k: int | None = None) -> list[dict]:
        """执行 1-3 个查询，返回本次命中/新增的证据（含 evidence_id）。"""
        top_k = top_k or self.per_query_top_k
        picked: list[dict] = []
        seen: set[str] = set()
        for q in [q for q in (queries or []) if isinstance(q, str) and q.strip()][:3]:
            hits = search_evidence(q, top_k=top_k, retriever=self.retriever,
                                   max_chars=self.max_chars)
            for rank, hit in enumerate(hits, 1):
                cid = hit["chunk_id"]
                if cid in self._by_chunk:
                    ev = self._by_chunk[cid]
                    if cid not in seen:
                        picked.append(ev)
                        seen.add(cid)
                    continue
                if len(self.items) >= self.max_total:
                    continue
                ev = dict(hit)
                ev["evidence_id"] = f"S{len(self.items) + 1}"
                ev["best_rank"] = rank
                self.items.append(ev)
                self._by_chunk[cid] = ev
                if cid not in seen:
                    picked.append(ev)
                    seen.add(cid)
        return picked

    def add(self, items: list[dict]) -> None:
        """直接登记外部证据（如确定性计算器结果），同样分配 [S#] 编号。"""
        for it in items or []:
            cid = it.get("chunk_id")
            if cid and cid in self._by_chunk:
                continue
            ev = dict(it)
            ev["evidence_id"] = f"S{len(self.items) + 1}"
            ev.setdefault("best_rank", 0)
            self.items.append(ev)
            if cid:
                self._by_chunk[cid] = ev

    def all(self) -> list[dict]:
        return list(self.items)

    def corpus(self) -> str:
        """所有证据原文拼成的语料（供护栏做数字溯源）。"""
        return "\n".join(x.get("text", "") for x in self.items)

    def format_for_prompt(self, max_items: int | None = None) -> str:
        """渲染进 final prompt 的证据块：带 [S#] 编号、来源与标题。"""
        items = self.items[:max_items] if max_items else self.items
        if not items:
            return "（本次未检索到本地知识库证据）"
        parts = []
        for x in items:
            head = f"[{x['evidence_id']}] 来源：{x.get('source', '未知')}"
            if x.get("title_path"):
                head += f" · {x['title_path']}"
            parts.append(f"{head}\n{x.get('text', '')}")
        return "\n\n".join(parts)
