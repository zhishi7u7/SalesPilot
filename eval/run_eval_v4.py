"""SalesPilot 评测 v4：多车型包 + 未见题 + 多轮对抗，按车型包分组切换与汇总。

跑法：
  ./.venv/bin/python eval/run_eval_v4.py --no-llm-judge --limit 10   # 冒烟
  ./.venv/bin/python eval/run_eval_v4.py                             # 全量（规则 + LLM rubric）
  ./.venv/bin/python eval/run_eval_v4.py --pack l8_demo              # 只跑某个车型包
  ./.venv/bin/python eval/run_eval_v4.py --update-baseline           # 写入 baseline_v4.json
  ./.venv/bin/python eval/run_eval_v4.py --gate                     # 与 baseline_v4.json 比门禁

产物：eval/results_v4.json、eval/report_v4.html、eval/baseline_v4.json
说明：l8_demo / m7_demo 是合成演示车型包，非官方口径，仅用于验证多车型泛化。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "eval"))

from app import config, packs, rag  # noqa: E402
from run_eval_v3 import build_report, check_gate, run_one, summarize  # noqa: E402

EVAL_DIR = BASE / "eval"
PACK_ORDER = ["es9", "l8_demo", "m7_demo"]


def _ensure_index() -> int:
    """确保当前车型包的集合已建索引；空集合则现场构建（不影响其他车型包集合）。"""
    try:
        col = rag.get_collection()
        n = col.count()
    except Exception:  # noqa: BLE001
        n = 0
    if n <= 0:
        stats = rag.build_index()
        return int(stats.get("chunks", 0))
    rag.reset_runtime()
    return int(n)


def _pack_table(by_pack: dict) -> str:
    rows = []
    for pid, s in by_pack.items():
        meta = next((p for p in packs.available_packs() if p["id"] == pid), {})
        label = meta.get("brand", pid) + ("（合成演示）" if meta.get("demo") else "")
        rows.append(
            f'<tr><td>{label}</td><td class="num">{s["total"]}</td>'
            f'<td class="num ok">{s["pass_rate_all"]}%</td><td class="num">{s["pass_rate_fact"]}%</td>'
            f'<td class="num">{s["pass_rate_unans"]}%</td><td class="num">{s["pass_rate_adversarial"]}%</td>'
            f'<td class="num bad">{s["hallucination_n"]}</td>'
            f'<td class="num">{s["retrieval_recall"]}% / {s["mrr"]}</td>'
            f'<td class="num">{s["context_precision"]}</td>'
            f'<td class="num">{s["ttft_p95"]}s / {s.get("high_risk_ttft_p95")}s</td>'
            f'<td class="num">{s["avg_answer_chars"]} 字</td>'
            f'<td class="num">{s["direct_sendable_rate"]}%</td></tr>'
        )
    return (
        '<h2>二、分车型包结果</h2>'
        '<table><thead><tr><th>车型包</th><th>题数</th><th>综合通过</th><th>事实题</th><th>不可答</th>'
        '<th>对抗</th><th>幻觉</th><th>召回 / MRR</th><th>context precision</th>'
        '<th>首字 P95（整体 / 高风险）</th><th>平均长度</th><th>可直发率</th></tr></thead><tbody>'
        + "".join(rows) + '</tbody></table>'
        '<div class="note"><b>合成演示数据声明</b>：l8_demo（理想 L8 风格）与 m7_demo（问界 M7 风格）的全部参数、价格、权益均为虚构，'
        '不代表相关品牌官方口径，仅用于验证车型包解耦与多车型泛化评测。</div>'
    )


def build_report_v4(summary: dict, by_pack: dict, results: list[dict], out: Path, baseline: dict | None = None):
    tmp = out.with_suffix(".tmp.html")
    build_report(summary, results, tmp, baseline=baseline)
    html = tmp.read_text(encoding="utf-8")
    tmp.unlink(missing_ok=True)
    import re as _re
    html = html.replace("评测报告 v3", "评测报告 v4")
    html = _re.sub(r"被测对象：.*? 销售 Agent", "被测对象：SalesPilot 多车型包（ES9 / L8 合成演示 / M7 合成演示） 销售 Agent", html)
    html = html.replace("（八档）", "（多车型包）")
    html = html.replace("<h2>二、分档结果</h2>", _pack_table(by_pack) + "<h2>三、分档结果</h2>")
    html = html.replace("<h2>三、dev / held-out</h2>", "<h2>四、数据划分（dev / held-out / unseen / pack-demo / adversarial）</h2>")
    html = html.replace("<h2>四、逐题明细</h2>", "<h2>五、逐题明细</h2>")
    html = html.replace("<h2>五、失败 / 待复核用例</h2>", "<h2>六、失败 / 待复核用例</h2>")
    note_old = "4. 样本 80 条、单次生成，结论只适用于本评测集；所有 100% 均限定在此范围内。"
    note_new = (f"4. 本次评测样本 {summary.get('total')} 条（多车型包）：ES9 既有 80 + 未见题 12 + L8/M7 合成演示包各 24 + 多轮对抗 12；"
                "单次生成，结论只适用于本评测集，所有 100% 均限定在此范围内。")
    html = html.replace(note_old, note_new)
    html = html.replace("3. 可直发率来自同模型 LLM rubric（deepseek-flash 自评，存在自我偏好与冗长偏置），仅作辅助参考，不替代人工复核。",
                        "3. 三层区分：规则层（确定性主判分）/ LLM rubric 与独立第二评审模型盲评（辅助参考，见 eval/blind_v4/report_blind.html）/ 人工待评（human_scores.csv 未自动填写，不伪造人工分）。")
    out.write_text(html, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=str(EVAL_DIR / "eval_set_v4.json"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--pack", default="")
    ap.add_argument("--tier", default="")
    ap.add_argument("--split", default="")
    ap.add_argument("--ids", default="")
    ap.add_argument("--no-llm-judge", action="store_true")
    ap.add_argument("--gate", action="store_true")
    ap.add_argument("--baseline", default=str(EVAL_DIR / "baseline_v4.json"))
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--out", default=str(EVAL_DIR / "results_v4.json"))
    ap.add_argument("--report", default=str(EVAL_DIR / "report_v4.html"))
    args = ap.parse_args()

    data = json.loads(Path(args.set).read_text(encoding="utf-8"))
    items = data["items"]
    if args.pack:
        items = [i for i in items if i.get("pack", "es9") == args.pack]
    if args.tier:
        items = [i for i in items if i["tier"] == args.tier]
    if args.split:
        items = [i for i in items if i.get("split") == args.split]
    if args.ids:
        wanted = set(args.ids.split(","))
        items = [i for i in items if i["id"] in wanted]
    if args.limit:
        items = items[: args.limit]
    if not items:
        print("没有匹配的评测用例", flush=True)
        sys.exit(2)

    use_llm = not args.no_llm_judge
    groups: dict[str, list[dict]] = {}
    for it in items:
        groups.setdefault(it.get("pack", "es9"), []).append(it)
    ordered = [p for p in PACK_ORDER if p in groups] + [p for p in groups if p not in PACK_ORDER]

    print(f"开始评测 v4：{len(items)} 条，车型包 {ordered}，LLM rubric={'开' if use_llm else '关'}", flush=True)
    results: list[dict] = []
    t_start = time.time()
    done = 0
    for pid in ordered:
        packs.activate(pid)
        rag.reset_runtime()
        n_chunks = _ensure_index()
        print(f"\n== 车型包 {pid}（{config.BRAND_NAME}）：{len(groups[pid])} 条，集合 {config.COLLECTION_NAME}（{n_chunks} 块）==", flush=True)
        for item in groups[pid]:
            r = run_one(item, use_llm_judge=use_llm)
            r["pack"] = pid
            results.append(r)
            done += 1
            lj = r.get("llm_judge") or {}
            print(f"[{done}/{len(items)}] {r['id']:6s} {pid:8s} {r['tier']:6s} {r['verdict']:6s} {r['elapsed']:5.1f}s "
                  f"ttft={r['ttft']} 工具={','.join(r['actions']) or '-'} 护栏={r['guardrail_action']} "
                  f"直发={lj.get('direct_sendable', '-')} | {r['reason'][:52]}", flush=True)

    summary = summarize(results)
    by_pack = {}
    for pid in ordered:
        rs = [r for r in results if r.get("pack") == pid]
        if rs:
            by_pack[pid] = summarize(rs)
    summary["by_pack"] = {pid: {"n": s["total"], "pass_rate_all": s["pass_rate_all"],
                               "direct_sendable_rate": s["direct_sendable_rate"],
                               "ttft_p95": s["ttft_p95"], "hallucination_n": s["hallucination_n"]}
                          for pid, s in by_pack.items()}
    out = {"summary": summary, "by_pack": by_pack, "results": results,
           "meta": {"model": config.LLM_MODEL, "set": args.set, "n": len(results), "packs": ordered,
                    "llm_judge": use_llm, "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "demo_notice": "l8_demo / m7_demo 为合成演示车型包，全部数据虚构、非官方口径"}}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    baseline = None
    bp = Path(args.baseline)
    if bp.exists() and not args.update_baseline:
        baseline = json.loads(bp.read_text(encoding="utf-8"))
    build_report_v4(summary, by_pack, results, Path(args.report), baseline=baseline)

    print("\n===== 汇总（全部车型包）=====", flush=True)
    for k, v in summary.items():
        if k not in ("tier_stats", "by_pack"):
            print(f"{k}: {v}", flush=True)
    print("\n===== 分车型包 =====", flush=True)
    for pid, s in by_pack.items():
        print(f"{pid}: n={s['total']} pass_all={s['pass_rate_all']}% fact={s['pass_rate_fact']}% unans={s['pass_rate_unans']}% "
              f"adv={s['pass_rate_adversarial']}% halluc={s['hallucination_n']} recall={s['retrieval_recall']}% mrr={s['mrr']} "
              f"cp={s['context_precision']} ttft_p95={s['ttft_p95']}s hr_ttft_p95={s.get('high_risk_ttft_p95')}s "
              f"avg_chars={s['avg_answer_chars']} direct={s['direct_sendable_rate']}%", flush=True)
    print(f"\n总耗时 {time.time()-t_start:.0f}s，结果: {args.out}，报告: {args.report}", flush=True)

    if args.update_baseline:
        bp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"基线已写入 {bp}", flush=True)

    if args.gate:
        if not bp.exists():
            print(f"门禁失败：基线不存在 {bp}", flush=True)
            sys.exit(1)
        base = json.loads(bp.read_text(encoding="utf-8"))
        ok, reasons = check_gate(summary, base)
        if ok:
            print("门禁通过：所有指标未退化", flush=True)
        else:
            print("门禁失败：", flush=True)
            for x in reasons:
                print(" -", x, flush=True)
            sys.exit(1)


if __name__ == "__main__":
    main()
