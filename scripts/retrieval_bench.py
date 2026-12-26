"""检索层基准：在 eval_set_v3 的 expect_sources 上计算 recall@5 / MRR / hit@1。

用法：
  ./.venv/bin/python scripts/retrieval_bench.py                     # 当前配置（BM25-only）
  ./.venv/bin/python scripts/retrieval_bench.py --compare-merge     # 对比逐块证据 vs 同来源合并（证据重排/压缩）
  EMBED_PROVIDER=local CHROMA_DIR=/tmp/salespilot_chroma_bge \
    ./.venv/bin/python scripts/retrieval_bench.py --build           # BGE 混合检索（独立临时索引）

说明：不传 --build 时直接使用现有 data/chroma 索引；传 --build 会先在 CHROMA_DIR 下重建索引。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import config, packs, rag  # noqa: E402
from app.rag import build_index, search_evidence  # noqa: E402
from app.tools.kb import EvidenceStore, merge_hits_by_source  # noqa: E402


def _evaluate(items, top_k, merged: bool):
    hit = top1 = 0
    mrr = 0.0
    cp_vals = []
    for it in items:
        if merged:
            ev = EvidenceStore()
            res = ev.search([it["question"]], top_k=top_k)
        else:
            res = search_evidence(it["question"], top_k=top_k)
        srcs = [r["source"] for r in res]
        exp = set(it.get("expect_sources") or [])
        if exp & set(srcs):
            hit += 1
            for rank, s in enumerate(srcs, 1):
                if s in exp:
                    mrr += 1.0 / rank
                    if rank == 1:
                        top1 += 1
                    break
        gk = it.get("gold_keywords") or []
        if gk and res:
            cp_vals.append(sum(1 for r in res if any(k in (r.get("text") or "") for k in gk)) / len(res))
    n = len(items)
    return {"n": n, "recall": round(hit / n * 100, 1) if n else None, "mrr": round(mrr / n, 3) if n else None,
            "hit1": round(top1 / n * 100, 1) if n else None,
            "context_precision_proxy": round(sum(cp_vals) / len(cp_vals), 3) if cp_vals else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=str(BASE / "eval" / "eval_set_v3.json"))
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--compare-merge", action="store_true", help="对比逐块证据与同来源合并（重排/压缩）")
    ap.add_argument("--pack", default="", help="只评测某个车型包（eval_set_v4 使用；默认当前 SALES_PACK）")
    args = ap.parse_args()

    if args.pack:
        packs.activate(args.pack)
        rag.reset_runtime()
    if args.build:
        stats = build_index()
        print(f"索引已重建: {stats} (embed_provider={config.EMBED_PROVIDER})")

    items = [i for i in json.loads(Path(args.set).read_text(encoding="utf-8"))["items"]
             if i.get("expect_sources") and not i.get("doc_id")
             and (not args.pack or i.get("pack", "es9") == args.pack)]
    print(f"provider={config.EMBED_PROVIDER} pack={packs.current_id()} top_k={args.top_k}")
    raw = _evaluate(items, args.top_k, merged=False)
    print(f"[逐块证据] n={raw['n']} recall@{args.top_k}={raw['recall']}% MRR={raw['mrr']} hit@1={raw['hit1']}% "
          f"context_precision_proxy={raw['context_precision_proxy']}")
    if args.compare_merge:
        merged = _evaluate(items, args.top_k, merged=True)
        print(f"[同来源合并] n={merged['n']} recall@{args.top_k}={merged['recall']}% MRR={merged['mrr']} hit@1={merged['hit1']}% "
              f"context_precision_proxy={merged['context_precision_proxy']}")
        ok = (merged["recall"] or 0) >= (raw["recall"] or 0)
        print(f"结论：召回{'不降，可采纳' if ok else '下降，不采纳'}（{raw['recall']}% → {merged['recall']}%），"
              f"precision proxy {raw['context_precision_proxy']} → {merged['context_precision_proxy']}")


if __name__ == "__main__":
    main()
