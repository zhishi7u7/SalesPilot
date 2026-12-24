"""检索层基准：在 eval_set_v3 的 expect_sources 上计算 recall@5 / MRR / hit@1。

用法：
  ./.venv/bin/python scripts/retrieval_bench.py                     # 当前配置（BM25-only）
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

from app import config  # noqa: E402
from app.rag import build_index, search_evidence  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=str(BASE / "eval" / "eval_set_v3.json"))
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--build", action="store_true")
    args = ap.parse_args()

    if args.build:
        stats = build_index()
        print(f"索引已重建: {stats} (embed_provider={config.EMBED_PROVIDER})")

    items = [i for i in json.loads(Path(args.set).read_text(encoding="utf-8"))["items"]
             if i.get("expect_sources") and not i.get("doc_id")]
    hit = top1 = 0
    mrr = 0.0
    for it in items:
        res = search_evidence(it["question"], top_k=args.top_k)
        srcs = [r["source"] for r in res]
        exp = set(it["expect_sources"])
        if exp & set(srcs):
            hit += 1
            for rank, s in enumerate(srcs, 1):
                if s in exp:
                    mrr += 1.0 / rank
                    if rank == 1:
                        top1 += 1
                    break
    n = len(items)
    print(f"provider={config.EMBED_PROVIDER} top_k={args.top_k} n={n}")
    print(f"recall@{args.top_k}: {hit}/{n} = {hit / n * 100:.1f}%")
    print(f"MRR: {mrr / n:.3f}   hit@1: {top1}/{n} = {top1 / n * 100:.1f}%")


if __name__ == "__main__":
    main()
