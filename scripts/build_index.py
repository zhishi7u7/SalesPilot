"""知识库建索引脚本：扫描 knowledge/ 目录 → 解析 → 切块 → 向量化入库。

用法: python scripts/build_index.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.rag import build_index, hybrid_search  # noqa: E402


def main():
    t0 = time.time()
    stats = build_index()
    print(f"[build_index] 完成: {stats['files']} 个文件, {stats['chunks']} 个切块, "
          f"向量通道={'开启' if stats['vector'] else '关闭(BM25-only)'}, 耗时 {time.time()-t0:.1f}s")

    # 自检：跑一条测试查询
    results = hybrid_search("电池安全有哪些保障", top_k=3)
    print("\n[自检] 测试查询「电池安全有哪些保障」Top3:")
    for i, r in enumerate(results, 1):
        print(f"  {i}. [{r['id']}] {r['text'][:80]}...")


if __name__ == "__main__":
    main()
