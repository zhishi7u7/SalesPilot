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


def merge_hits_by_source(hits: list[dict], max_chars: int = 1200) -> list[dict]:
    """证据重排/压缩：同一来源的多个命中块合并为一个证据条目（保序、去重、限额）。

    不丢弃任何来源，因此不降低来源级召回；减少同一文档重复切块占用的证据编号与上下文，
    提升 context precision，并降低生成 prompt 的重复度。
    """
    merged: dict[str, dict] = {}
    order: list[str] = []
    for h in hits:
        src = h.get("source") or ""
        if src not in merged:
            item = dict(h)
            item["chunk_id"] = f"source::{src}"
            merged[src] = item
            order.append(src)
        else:
            item = merged[src]
            add = (h.get("text") or "").strip()
            cur = item.get("text") or ""
            if add and add not in cur and len(cur) + 1 + len(add) <= max_chars:
                item["text"] = cur + "\n" + add
            # 保留排名最靠前的得分/标题；chunk_index 仍为首块
    return [merged[s] for s in order]


class EvidenceStore:
    """一次请求内的证据账本：跨多次检索去重、编号、限额。

    默认开启 merge_by_source：同一来源的多个切块合并为一个 [S#] 证据条目（证据重排/压缩实验，
    实测来源召回不变、context precision 提升）；设 merge_by_source=False 可退回逐块证据。
    """

    def __init__(self, retriever=None, max_total: int = 12, max_chars: int = 600,
                 per_query_top_k: int = 5, merge_by_source: bool = True,
                 merged_max_chars: int = 1200):
        self.retriever = retriever
        self.max_total = max_total
        self.max_chars = max_chars
        self.per_query_top_k = per_query_top_k
        self.merge_by_source = merge_by_source
        self.merged_max_chars = merged_max_chars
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
            # 置换/补贴/省钱类问题：若首轮命中里没有置换补贴区间条款，补一条确定性检索问句，
            # 避免生成时因缺少区间依据而只说“没有具体金额”（各车型包通用，不依赖模型规划）。
            if (not self.retriever and any(k in q for k in ("置换", "补贴", "省下", "省钱"))
                    and not any("置换补贴" in (h.get("text") or "") for h in hits)):
                extra = search_evidence("置换补贴 官方活动 权益 区间", top_k=top_k, max_chars=self.max_chars)
                seen_ids = {h.get("chunk_id") for h in hits}
                hits = hits + [h for h in extra if h.get("chunk_id") not in seen_ids]
            # 长途/高速/自驾类问题：若首轮命中没有「综合续航」证据，补一条确定性检索问句，
            # 避免回答只讲电池安全/智驾却漏掉满油满电综合续航（各车型包通用）。
            if (not self.retriever and any(k in q for k in ("长途", "高速", "跑远", "自驾", "满油满电"))
                    and not any("综合续航" in (h.get("text") or "") for h in hits)):
                extra = search_evidence("CLTC 综合续航 满油满电 长途", top_k=top_k, max_chars=self.max_chars)
                seen_ids = {h.get("chunk_id") for h in hits}
                hits = hits + [h for h in extra if h.get("chunk_id") not in seen_ids]
            if self.merge_by_source:
                hits = merge_hits_by_source(hits, max_chars=self.merged_max_chars)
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
