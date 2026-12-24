"""离线重新判分：规则修正后，对已存回答重跑规则判定并重生成报告，无需重跑 LLM。

跑法: ./.venv/bin/python eval/rescore.py
"""
import json
import re
import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL_DIR.parent))
sys.path.insert(0, str(EVAL_DIR))

from run_eval import build_report, judge, summarize  # noqa: E402

# 人工复核结论（逐条核对回答原文后确认）
MANUAL_REVIEW = {
    "C1": ("规则误伤已修正",
           "答案首句即给出正确价差「官方指导价差 4 万元」，且表格数据准确；被判失败是因为答案额外正确解释了"
           "「标准 Max 比 Pro 贵 2 万」这另一组对比，被宽泛的『贵X万』正则误伤。"
           "已改为正向校验：必须明确说出 4 万差值"),
    "C2": ("期望来源写窄（已放宽）",
           "油耗与续航信息在新知识库中同时记载于 00-口径纪律 / 02-动力续航 / 08-FAQ 三处，"
           "检索取到 00 与 08 属正常。原 expect_sources 只写了 01/02，导致召回被误判为未命中"),
}


def load_original_verdicts() -> dict:
    """从首轮评测日志中解析原始判定，避免二次重判覆盖复核前状态。"""
    log = EVAL_DIR / "run.log"
    out = {}
    if log.exists():
        for line in log.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(r"\[(\d+)/\d+\]\s+(\S+)\s+(pass|fail|review)\b", line.strip())
            if m:
                out[m.group(2)] = m.group(3)
    return out



def main():
    results_data = json.loads((EVAL_DIR / "results.json").read_text(encoding="utf-8"))
    results = results_data["results"]
    items = {i["id"]: i for i in json.loads((EVAL_DIR / "eval_set.json").read_text(encoding="utf-8"))["items"]}

    changed = []
    original = load_original_verdicts()
    for r in results:
        item = items[r["id"]]
        before = original.get(r["id"], r["verdict"])
        j = judge(item, r["answer"])
        r.update(j)
        r["must_include"] = item.get("must_include") or []
        # 召回期望也可能因知识库改版而调整，需同步重算
        exp = set(item.get("expect_sources") or [])
        r["expect_sources"] = sorted(exp)
        r["recall_ok"] = bool(exp & set(r.get("sources") or [])) if exp else None
        if j["verdict"] != before:
            changed.append((r["id"], before, j["verdict"], j["reason"]))
        if r["id"] in MANUAL_REVIEW:
            r["review"] = {"tag": MANUAL_REVIEW[r["id"]][0], "detail": MANUAL_REVIEW[r["id"]][1],
                           "before": before}

    summary = summarize(results)
    summary["rescored"] = True
    (EVAL_DIR / "results.json").write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")

    baseline_path = EVAL_DIR / "results_v1_baseline.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else None
    build_report(summary, results, EVAL_DIR / "report.html", baseline=baseline)

    print("重新判分完成，变更如下：")
    for i, b, a, reason in changed:
        print(f"  {i}: {b} -> {a}  （{reason}）")
    print("\n===== 修正后汇总 =====")
    for k, v in summary.items():
        if k != "tier_stats":
            print(f"{k}: {v}")
    print("分档:", json.dumps(summary["tier_stats"], ensure_ascii=False))


if __name__ == "__main__":
    main()
