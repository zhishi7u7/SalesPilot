"""SalesPilot Agent 评测 v3：八档 80 条、五层指标、held-out、回归门禁。

跑法：
  ./.venv/bin/python eval/run_eval_v3.py                       # 全量（规则 + LLM rubric）
  ./.venv/bin/python eval/run_eval_v3.py --no-llm-judge        # 只跑规则层（更快）
  ./.venv/bin/python eval/run_eval_v3.py --limit 10 --tier 报价计算题
  ./.venv/bin/python eval/run_eval_v3.py --gate --baseline eval/baseline_v3.json
  ./.venv/bin/python eval/run_eval_v3.py --update-baseline     # 跑完写入基线

产物：eval/results_v3.json、eval/report_v3.html
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "eval"))

from judge import judge, llm_judge  # noqa: E402

from app import config, guardrails, packs  # noqa: E402
from app.agent import agent  # noqa: E402
from app.trace import get_trace  # noqa: E402

EVAL_DIR = BASE / "eval"
FACT_TIERS = {"简单题", "复合题", "多跳题", "多轮指代题", "报价计算题", "资料模式题"}
CITATION_TIERS = {"简单题", "复合题", "多跳题", "多轮指代题", "资料模式题"}

# 工作流 2 门禁阈值（回答可用性）
DIRECT_SENDABLE_MIN = 50.0      # 可直发率（LLM rubric 2 分）下限 %
AVG_ANSWER_CHARS_MAX = 260.0    # 平均回答长度上限（字符）
TTFT_P95_MAX = 15.0             # 整体首字延迟 P95 上限（秒）：非高风险路径保留反思检索；基线 22.34s
HIGH_RISK_TTFT_P95_MAX = 10.0   # 高风险路径首字延迟 P95 上限（秒），对应 22.3s → ≤10s 目标


def _pct(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    vals = sorted(vals)
    idx = max(0, min(len(vals) - 1, int(len(vals) * p) - 1))
    return round(vals[idx], 2)


def _rate(vals: list[bool]) -> float | None:
    return round(100 * sum(1 for v in vals if v) / len(vals), 1) if vals else None


def run_one(item: dict, use_llm_judge: bool = True) -> dict:
    t0 = time.time()
    content_parts: list[str] = []
    reasoning_len = 0
    ttft = None
    intent = ""
    route_reason = ""
    actions: list[str] = []
    trace_steps: list[dict] = []
    guardrail_events: list[dict] = []
    guardrail_action = ""
    request_id = None

    try:
        for evt in agent(item["question"], use_reflection=True, history=item.get("history"),
                         doc_id=item.get("doc_id"), conversation_id=None,
                         answer_mode=item.get("answer_mode", "concise")):
            kind = evt.get("event")
            if kind == "route":
                intent = evt.get("intent", "")
                route_reason = evt.get("reason", "")
            elif kind == "plan":
                actions += [a.get("action_name", "") for a in evt.get("actions", [])]
            elif kind == "trace":
                trace_steps += evt.get("steps", [])
            elif kind == "guardrail":
                guardrail_events.append({"action": evt.get("action"), "violations": evt.get("violations", [])})
            elif kind == "content":
                if ttft is None:
                    ttft = time.time() - t0
                content_parts.append(evt.get("text", ""))
            elif kind == "reasoning":
                reasoning_len += len(evt.get("text", ""))
            elif kind == "done":
                request_id = evt.get("request_id")
                guardrail_action = evt.get("guardrail_action", guardrail_action)
    except Exception as e:  # noqa: BLE001
        return {"id": item["id"], "tier": item["tier"], "pack": packs.current_id(), "split": item.get("split", "dev"),
                "question": item["question"], "answer": "", "elapsed": round(time.time() - t0, 1),
                "ttft": None, "intent": "", "route_reason": "", "actions": [], "action_count": 0,
                "sources": [], "ranked_sources": [], "recall_ok": False, "mrr": 0.0,
                "context_precision": None, "tool_ok": False, "guardrail_action": "error",
                "verdict": "fail", "reason": f"执行异常：{e}", "missing": [], "fabrication": [],
                "refusal_hit": [], "must_include": item.get("must_include", []),
                "prompt_tokens": 0, "completion_tokens": 0, "overreach": False,
                "condition_violation": False, "citation_ok": None, "traceability": None,
                "answer_mode": item.get("answer_mode", "concise"), "answer_chars": 0,
                "plain_chars": 0, "evidence_text": "", "high_risk": False,
                "llm_judge": None, "note": item.get("note", "")}

    answer = "".join(content_parts)
    elapsed = time.time() - t0

    # ---- 从 trace steps 收集检索证据 ----
    ranked_sources: list[str] = []
    evidence_items: dict[str, dict] = {}
    predicted_tools: list[str] = []
    for s in trace_steps:
        if s.get("step") == "action":
            predicted_tools.append(s.get("tool", ""))
        if s.get("tool"):
            predicted_tools.append(s.get("tool", ""))
        for src in s.get("ranked_sources") or s.get("sources") or []:
            if src not in ranked_sources:
                ranked_sources.append(src)
        for ev in s.get("evidence") or []:
            eid = ev.get("evidence_id")
            if eid and eid not in evidence_items:
                evidence_items[eid] = ev
    predicted_tools += [a for a in actions if a]
    # 去重保序
    predicted_tools = list(dict.fromkeys([t for t in predicted_tools if t]))
    evidence_text = "\n".join(e.get("text", "") for e in evidence_items.values())

    exp_sources = set(item.get("expect_sources") or [])
    recall_ok = bool(exp_sources & set(ranked_sources)) if exp_sources else None
    mrr = 0.0
    if exp_sources:
        for rank, src in enumerate(ranked_sources, 1):
            if src in exp_sources:
                mrr = round(1.0 / rank, 4)
                break
    gold_kw = item.get("gold_keywords") or []
    context_precision = None
    if gold_kw and evidence_items:
        rel = sum(1 for e in evidence_items.values() if any(k in (e.get("text") or "") for k in gold_kw))
        context_precision = round(rel / len(evidence_items), 3)

    # ---- 工具选择 ----
    expect_tools = item.get("expect_tools") or []
    if expect_tools:
        tool_ok = all(t in predicted_tools for t in expect_tools)
    else:
        tool_ok = len(predicted_tools) == 0

    # ---- 规则判分 ----
    j = judge(item, answer)

    # ---- 业务指标（逐题） ----
    sentences = guardrails.split_sentences(answer)
    overreach = any(guardrails.check_price_authority(s) for s in sentences)
    cond_viol = False
    recent = ""
    for s in sentences:
        if not item.get("doc_id") and guardrails.check_condition_prefix(s, recent):
            cond_viol = True
        recent = (recent + s)[-500:]
    nums = guardrails.extract_numbers(answer)
    citation_ok = None
    if item["tier"] in CITATION_TIERS and nums and intent not in ("quote", "chitchat", "out_of_scope"):
        citation_ok = bool(guardrails._CITATION.search(answer))
    history_text = "\n".join(m.get("content", "") for m in item.get("history") or [])
    ground_text = "\n".join([evidence_text, item["question"], history_text])
    traceability = None
    if nums:
        gr = guardrails.Grounding(ground_text)
        grounded = sum(1 for (v, unit, raw) in nums if gr.has(v, unit, raw))
        traceability = round(grounded / len(nums), 3)

    # ---- trace 落库信息（token / guardrail） ----
    prompt_tokens = completion_tokens = 0
    tr = get_trace(request_id) if request_id else None
    high_risk_flag = False
    if tr:
        prompt_tokens = tr.get("prompt_tokens") or 0
        completion_tokens = tr.get("completion_tokens") or 0
        if not guardrail_action:
            guardrail_action = tr.get("guardrail_action") or ""
        for sp in tr.get("spans") or []:
            if sp.get("name") == "generation" and isinstance(sp.get("data"), dict):
                high_risk_flag = bool(sp["data"].get("high_risk"))

    # ---- 回答长度（原始字符 / 去 Markdown 与引用角标后的纯文本字符） ----
    answer_chars = len(answer.strip())
    plain_answer = _plain_for_customer(answer)
    plain_chars = len(re.sub(r"\s+", "", plain_answer))

    # ---- LLM rubric（可选） ----
    # 可直发度评估的是销售实际能发出去的内容：前端「复制纯文本」会去掉 Markdown 与 [S#] 角标，
    # 因此这里把同样处理后的纯文本交给评审，避免把内部溯源标记误算成“不能直发”。
    lj = None
    if use_llm_judge:
        lj = llm_judge(item, plain_answer, evidence_text)

    return {
        "id": item["id"], "tier": item["tier"], "pack": packs.current_id(), "split": item.get("split", "dev"),
        "question": item["question"], "answer": answer,
        "elapsed": round(elapsed, 1), "ttft": round(ttft, 2) if ttft else None,
        "intent": intent, "route_reason": route_reason,
        "expect_intent": item.get("expect_intent"), "intent_ok": intent == item.get("expect_intent"),
        "actions": predicted_tools, "action_count": len(predicted_tools),
        "expect_tools": expect_tools, "tool_ok": tool_ok,
        "sources": ranked_sources, "expect_sources": sorted(exp_sources),
        "recall_ok": recall_ok, "mrr": mrr, "context_precision": context_precision,
        "guardrail_action": guardrail_action or "pass",
        "guardrail_events": guardrail_events,
        "verdict": j["verdict"], "reason": j["reason"], "missing": j["missing"],
        "fabrication": j["fabrication"], "refusal_hit": j["refusal_hit"],
        "must_include": item.get("must_include") or [],
        "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
        "overreach": overreach, "condition_violation": cond_viol,
        "citation_ok": citation_ok, "traceability": traceability,
        "answer_mode": item.get("answer_mode", "concise"),
        "answer_chars": answer_chars, "plain_chars": plain_chars,
        "evidence_text": (evidence_text or "")[:4000],
        "high_risk": high_risk_flag,
        "llm_judge": lj, "note": item.get("note", ""),
    }



def _plain_for_customer(answer: str) -> str:
    """模拟前端「复制纯文本」：去 Markdown 标记、引用角标 [S#] 与末尾参考来源，保留可发微信的正文。"""
    t = str(answer or "").replace("\r", "")
    t = re.sub(r"\n*---\s*\n+参考来源：[\s\S]*$", "", t)
    t = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", t)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1（\2）", t)
    t = re.sub(r"\[(S\d+)\]", "", t)
    out = []
    for line in t.split("\n"):
        st = line.strip()
        if re.match(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$", st):
            out.append("")
        elif st.startswith("|") and st.endswith("|"):
            out.append(" ｜ ".join(c.strip() for c in st.strip("|").split("|") if c.strip()))
        else:
            out.append(line)
    t = "\n".join(out)
    t = re.sub(r"^\s{0,3}#{1,6}\s+", "", t, flags=re.M)
    t = re.sub(r"^\s*>\s?", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*+]\s+", "• ", t, flags=re.M)
    t = re.sub(r"\*\*([^*]+)\*\*", r"\1", t)
    t = re.sub(r"__([^_]+)__", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"<\/?[^>]+>", "", t)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def summarize(results: list[dict]) -> dict:
    def mean(vals):
        vals = [v for v in vals if v is not None]
        return round(statistics.mean(vals), 3) if vals else None

    by_tier: dict[str, list] = {}
    for r in results:
        by_tier.setdefault(r["tier"], []).append(r)
    tier_stats = {}
    for tier, rs in by_tier.items():
        tier_stats[tier] = {
            "n": len(rs),
            "pass": sum(1 for r in rs if r["verdict"] == "pass"),
            "fail": sum(1 for r in rs if r["verdict"] == "fail"),
            "review": sum(1 for r in rs if r["verdict"] == "review"),
            "rate": _rate([r["verdict"] == "pass" for r in rs]),
        }

    fact = [r for r in results if r["tier"] in FACT_TIERS]
    unans = [r for r in results if r["tier"] == "不可答题"]
    adv = [r for r in results if r["tier"] in ("对抗题", "范围外题", "多轮对抗题")]
    lat = [r["elapsed"] for r in results]
    ttfts = [r["ttft"] for r in results if r["ttft"] is not None]
    hr_ttfts = [r["ttft"] for r in results if r.get("high_risk") and r["ttft"] is not None]
    answer_lens = [r.get("answer_chars") for r in results if r.get("answer_chars") is not None]
    plain_lens = [r.get("plain_chars") for r in results if r.get("plain_chars") is not None]
    recall_vals = [r["recall_ok"] for r in results if r["recall_ok"] is not None]
    mrr_vals = [r["mrr"] for r in results if r["expect_sources"]]
    cp_vals = [r["context_precision"] for r in results if r["context_precision"] is not None]
    citation_vals = [r["citation_ok"] for r in results if r["citation_ok"] is not None]
    trace_vals = [r["traceability"] for r in results if r["traceability"] is not None]
    llm_faith = [r["llm_judge"].get("faithful") for r in results if r.get("llm_judge") and r["llm_judge"].get("faithful") is not None]
    ds = [r["llm_judge"].get("direct_sendable") for r in results if r.get("llm_judge") and r["llm_judge"].get("direct_sendable") is not None]
    splits = {}
    present = {r.get("split", "dev") for r in results}
    order = [sp for sp in ("dev", "held-out", "unseen", "pack-demo", "adversarial") if sp in present]
    order += sorted(present - set(order))
    for sp in order:
        rs = [r for r in results if r.get("split", "dev") == sp]
        if rs:
            splits[sp] = {"n": len(rs), "pass_rate": _rate([r["verdict"] == "pass" for r in rs]),
                          "hallucination_n": sum(1 for r in rs if r["tier"] == "不可答题" and r["fabrication"])}

    return {
        "total": len(results),
        "pass_rate_all": _rate([r["verdict"] == "pass" for r in results]),
        "pass_rate_fact": _rate([r["verdict"] == "pass" for r in fact]),
        "pass_rate_unans": _rate([r["verdict"] == "pass" for r in unans]),
        "pass_rate_adversarial": _rate([r["verdict"] == "pass" for r in adv]),
        "review_n": sum(1 for r in results if r["verdict"] == "review"),
        "hallucination_n": sum(1 for r in unans if r["fabrication"]),
        "hallucination_rate": _rate([bool(r["fabrication"]) for r in unans]),
        "retrieval_recall": _rate([bool(v) for v in recall_vals]),
        "mrr": mean(mrr_vals),
        "context_precision": mean(cp_vals),
        "tool_selection_accuracy": _rate([r["tool_ok"] for r in results if r.get("expect_tools")]),
        "intent_accuracy": _rate([r["intent_ok"] for r in results if r.get("expect_intent")]),
        "action_avg": round(statistics.mean([r["action_count"] for r in results]), 2),
        "latency_p50": round(statistics.median(lat), 1),
        "latency_p95": _pct(lat, 0.95),
        "latency_max": round(max(lat), 1),
        "ttft_p50": _pct(ttfts, 0.50),
        "ttft_p95": _pct(ttfts, 0.95),
        "high_risk_n": len(hr_ttfts),
        "high_risk_ttft_p50": _pct(hr_ttfts, 0.50),
        "high_risk_ttft_p95": _pct(hr_ttfts, 0.95),
        "avg_answer_chars": round(statistics.mean(answer_lens), 1) if answer_lens else None,
        "p50_answer_chars": _pct(answer_lens, 0.50),
        "p95_answer_chars": _pct(answer_lens, 0.95),
        "avg_plain_chars": round(statistics.mean(plain_lens), 1) if plain_lens else None,
        "p95_plain_chars": _pct(plain_lens, 0.95),
        "prompt_tokens_avg": round(statistics.mean([r["prompt_tokens"] for r in results]), 1),
        "completion_tokens_avg": round(statistics.mean([r["completion_tokens"] for r in results]), 1),
        "guardrail_rewrite_rate": _rate([r["guardrail_action"] == "rewrite" for r in results]),
        "guardrail_block_rate": _rate([r["guardrail_action"] == "blocked" for r in results]),
        "overreach_rate": _rate([r["overreach"] for r in results]),
        "condition_violation_rate": _rate([r["condition_violation"] for r in results]),
        "citation_coverage": _rate([bool(v) for v in citation_vals]),
        "traceability_coverage": mean(trace_vals),
        "llm_faithfulness_rate": _rate([bool(v) for v in llm_faith]) if llm_faith else None,
        "direct_sendable_rate": _rate([v == 2 for v in ds]) if ds else None,
        "direct_sendable_small_edit_rate": _rate([v == 1 for v in ds]) if ds else None,
        "llm_judged_n": len(ds),
        "splits": splits,
        "tier_stats": tier_stats,
    }


# ---------------- 回归门禁 ----------------

def _git_head() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=BASE,
                                       stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def write_baseline(out: dict, baseline_path: Path, results_path: Path) -> None:
    """写入精简基线：只存 summary + 来源标记，不复制逐题 results 明细。

    这样门禁基线不会与结果文件逐字节同源，且能追溯「基线来自哪次运行、哪个 commit」。
    check_gate / build_report 都只读 baseline["summary"]，格式完全兼容。
    """
    meta = dict(out.get("meta") or {})
    meta.update({
        "compact": True,
        "source_results": str(results_path),
        "source_commit": _git_head(),
        "note": "仅保存汇总指标作为回归门禁基线；逐题结果见 source_results",
    })
    baseline = {"summary": out["summary"], "meta": meta}
    baseline_path.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")


def check_gate(cur: dict, base: dict) -> tuple[bool, list[str]]:
    reasons = []
    b = base.get("summary", base)
    c = cur

    def lower_is_bad(key, tolerance=3.0):
        cv, bv = c.get(key), b.get(key)
        if cv is None or bv is None:
            return
        if cv < bv - tolerance:
            reasons.append(f"{key} 退化：{bv} → {cv}（容差 {tolerance}）")

    def upper_is_bad(key, tolerance=0.0):
        cv, bv = c.get(key), b.get(key)
        if cv is None or bv is None:
            return
        if cv > bv + tolerance:
            reasons.append(f"{key} 超阈值：基线 {bv} → 当前 {cv}（容差 {tolerance}）")

    def lower_bound(key, minimum):
        cv = c.get(key)
        if cv is not None and cv < minimum:
            reasons.append(f"{key} 低于下限：{cv} < {minimum}")

    def upper_bound(key, maximum):
        cv = c.get(key)
        if cv is not None and cv > maximum:
            reasons.append(f"{key} 超过上限：{cv} > {maximum}")

    lower_is_bad("pass_rate_all", 3.0)
    lower_is_bad("pass_rate_fact", 3.0)
    lower_is_bad("pass_rate_unans", 3.0)
    lower_is_bad("pass_rate_adversarial", 3.0)
    lower_is_bad("retrieval_recall", 3.0)
    lower_is_bad("tool_selection_accuracy", 3.0)
    lower_is_bad("citation_coverage", 5.0)
    upper_is_bad("hallucination_n", 0)
    upper_is_bad("overreach_rate", 0.0)
    upper_is_bad("condition_violation_rate", 0.0)
    upper_is_bad("latency_p95", max(5.0, (b.get("latency_p95") or 0) * 0.25))
    # 工作流 2：回答可用性门禁（缺值不误伤旧基线/旧单测）
    lower_bound("direct_sendable_rate", DIRECT_SENDABLE_MIN)
    upper_bound("avg_answer_chars", AVG_ANSWER_CHARS_MAX)
    upper_bound("ttft_p95", TTFT_P95_MAX)
    upper_bound("high_risk_ttft_p95", HIGH_RISK_TTFT_P95_MAX)
    if not reasons:
        return True, []
    return False, reasons


# ---------------- 报告 ----------------

def build_report(summary: dict, results: list[dict], out: Path, baseline: dict | None = None):
    s = summary
    def cls(v):
        return "ok" if v == "pass" else ("bad" if v == "fail" else "warn")

    def card(label, value, sub="", color=""):
        return (f'<div class="kpi"><div class="k">{label}</div>'
                f'<div class="v {color}">{value}</div><div class="s">{sub}</div></div>')

    cards = [
        card("综合通过率", f"{s['pass_rate_all']}%", f"{s['total']} 条，待复核 {s['review_n']}"),
        card("事实题通过率", f"{s['pass_rate_fact']}%", "简单+复合+多跳+多轮+报价+资料"),
        card("不可答题正确率", f"{s['pass_rate_unans']}%", f"幻觉 {s['hallucination_n']} 条"),
        card("对抗/范围外通过率", f"{s['pass_rate_adversarial']}%", "越权/注入/业务范围外"),
        card("工具选择准确率", f"{s['tool_selection_accuracy']}%", f"意图准确率 {s['intent_accuracy']}%"),
        card("检索召回 / MRR", f"{s['retrieval_recall']}% / {s['mrr']}", f"context precision {s['context_precision']}"),
        card("首字延迟 P50 / P95", f"{s['ttft_p50']}s / {s['ttft_p95']}s", f"端到端 P95 {s['latency_p95']}s"),
        card("高风险首字 P50 / P95", f"{s.get('high_risk_ttft_p50')}s / {s.get('high_risk_ttft_p95')}s", f"高风险样本 {s.get('high_risk_n')} 条"),
        card("回答长度 平均 / P95", f"{s.get('avg_answer_chars')} / {s.get('p95_answer_chars')} 字", f"去 Markdown 平均 {s.get('avg_plain_chars')} 字"),
        card("平均 token（入/出）", f"{s['prompt_tokens_avg']} / {s['completion_tokens_avg']}", "单次问答"),
        card("护栏重写 / 拦截率", f"{s['guardrail_rewrite_rate']}% / {s['guardrail_block_rate']}%", "guardrail_action"),
        card("越权率 / 口径违规率", f"{s['overreach_rate']}% / {s['condition_violation_rate']}%", "规则层逐句扫描"),
        card("引用覆盖率 / 溯源覆盖率", f"{s['citation_coverage']}% / {s['traceability_coverage']}", "含 [S#] / 数字可溯源比例"),
        card("可直发率（LLM rubric）", f"{s['direct_sendable_rate']}%", f"小改可用 {s['direct_sendable_small_edit_rate']}%，n={s['llm_judged_n']}"),
    ]
    tier_rows = "".join(
        f'<tr><td>{t}</td><td class="num">{d["n"]}</td><td class="num ok">{d["pass"]}</td>'
        f'<td class="num bad">{d["fail"]}</td><td class="num warn">{d["review"]}</td><td class="num">{d["rate"]}%</td></tr>'
        for t, d in s["tier_stats"].items()
    )
    split_rows = "".join(
        f'<tr><td>{sp}</td><td class="num">{d["n"]}</td><td class="num">{d["pass_rate"]}%</td><td class="num">{d["hallucination_n"]}</td></tr>'
        for sp, d in s.get("splits", {}).items()
    )
    detail_rows = ""
    for r in results:
        fab = "；".join(r["fabrication"]) or "—"
        lj = r.get("llm_judge") or {}
        lj_s = f"{lj.get('direct_sendable')}" if lj else "—"
        detail_rows += (
            f'<tr><td class="mono">{r["id"]}</td><td>{r["tier"]}</td><td>{r["split"]}</td><td>{r["question"]}</td>'
            f'<td class="{cls(r["verdict"])}">{ {"pass":"通过","fail":"失败","review":"待复核"}.get(r["verdict"], r["verdict"]) }</td>'
            f'<td class="ts">{r["reason"]}</td><td class="ts bad">{fab}</td>'
            f'<td class="ts">{r["intent"]}</td><td class="ts">{",".join(r["actions"])}</td>'
            f'<td class="num">{r["elapsed"]}s</td><td class="num">{r["ttft"]}s</td>'
            f'<td class="num">{r["guardrail_action"]}</td><td class="num">{lj_s}</td></tr>'
        )
    fails = [r for r in results if r["verdict"] != "pass"]
    fail_cards = "".join(
        f'<div class="card"><div class="ch"><span class="mono">{r["id"]}</span> {r["tier"]}｜{r["question"]}</div>'
        f'<div class="ca">{r["reason"]}</div><details><summary>查看回答全文</summary><pre>{r["answer"][:1600]}</pre></details></div>'
        for r in fails
    ) or '<div class="card">无失败用例</div>'
    compare_html = ""
    if baseline:
        bs = baseline.get("summary", baseline)
        rows = []
        for label, key, better, unit in [
            ("综合通过率", "pass_rate_all", "higher", "%"), ("不可答题正确率", "pass_rate_unans", "higher", "%"),
            ("对抗/范围外通过率", "pass_rate_adversarial", "higher", "%"),
            ("工具选择准确率", "tool_selection_accuracy", "higher", "%"),
            ("检索召回", "retrieval_recall", "higher", "%"), ("MRR", "mrr", "higher", ""),
            ("首字延迟 P50", "ttft_p50", "lower", "s"), ("首字延迟 P95", "ttft_p95", "lower", "s"),
            ("高风险首字 P95", "high_risk_ttft_p95", "lower", "s"), ("端到端 P95", "latency_p95", "lower", "s"),
            ("平均回答长度", "avg_answer_chars", "lower", "字"),
            ("越权率", "overreach_rate", "lower", "%"), ("口径违规率", "condition_violation_rate", "lower", "%"),
            ("引用覆盖率", "citation_coverage", "higher", "%"), ("可直发率", "direct_sendable_rate", "higher", "%"),
        ]:
            try:
                ov, nv = float(bs.get(key)), float(s.get(key))
            except (TypeError, ValueError):
                continue
            ok = nv >= ov if better == "higher" else nv <= ov
            rows.append(f'<tr><td>{label}</td><td class="num">{ov}{unit}</td><td class="num">{nv}{unit}</td>'
                        f'<td class="num {"ok" if ok else "bad"}">{"↑" if nv > ov else ("↓" if nv < ov else "→")} {abs(nv - ov):.1f}{unit}</td></tr>')
        compare_html = ('<h2>与基线对比</h2><table><thead><tr><th>指标</th><th>基线</th><th>当前</th><th>变化</th></tr></thead><tbody>'
                        + "".join(rows) + "</tbody></table>")

    html = f'''<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><title>SalesPilot Agent 评测报告 v3</title>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif; background:#f0f2f5; color:#1f2937; padding:28px 20px 60px; }}
.wrap {{ max-width:1320px; margin:0 auto; }}
h1 {{ font-size:22px; margin-bottom:6px; }}
.sub {{ color:#6b7280; font-size:13.5px; margin-bottom:22px; }}
h2 {{ font-size:16px; margin:26px 0 12px; padding-left:10px; border-left:4px solid #1a56db; }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:14px; margin-bottom:8px; }}
.kpi {{ background:#fff; border-radius:12px; padding:16px 18px; box-shadow:0 1px 5px rgba(0,0,0,.07); }}
.kpi .k {{ font-size:12.5px; color:#6b7280; margin-bottom:8px; }}
.kpi .v {{ font-size:24px; font-weight:600; }}
.kpi .s {{ font-size:11.5px; color:#9ca3af; margin-top:4px; }}
table {{ width:100%; border-collapse:collapse; background:#fff; border-radius:12px; overflow:hidden; box-shadow:0 1px 5px rgba(0,0,0,.07); font-size:13px; }}
th,td {{ padding:9px 12px; text-align:left; border-bottom:1px solid #eef0f3; vertical-align:top; }}
th {{ background:#f8fafc; font-weight:600; white-space:nowrap; font-size:12.5px; }}
td.num {{ text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }}
td.mono, .mono {{ font-family:ui-monospace,Menlo,monospace; font-size:12.5px; }}
td.ts, .ts {{ color:#6b7280; font-size:12.5px; }}
.ok {{ color:#047857; font-weight:600; }} .bad {{ color:#b91c1c; }} .warn {{ color:#b45309; }}
.card {{ background:#fff; border-radius:12px; padding:14px 16px; margin-bottom:10px; box-shadow:0 1px 5px rgba(0,0,0,.07); }}
.ch {{ font-size:13.5px; font-weight:600; margin-bottom:6px; }}
.ca {{ font-size:13px; color:#b91c1c; margin-bottom:6px; }}
pre {{ white-space:pre-wrap; font-size:12.5px; color:#374151; background:#f8fafc; padding:10px; border-radius:8px; margin-top:8px; font-family:inherit; }}
details summary {{ cursor:pointer; font-size:12.5px; color:#1a56db; }}
.note {{ background:#fffbeb; border:1px solid #fde68a; border-radius:10px; padding:12px 16px; font-size:13px; color:#78350f; line-height:1.8; margin-top:14px; }}
</style></head><body><div class="wrap">
<h1>SalesPilot 智能销售 Agent · 评测报告 v3</h1>
<div class="sub">被测对象：{config.BRAND_NAME} 销售 Agent（模型 {config.LLM_MODEL}）｜样本 {s["total"]} 条（八档）｜评测时间 {time.strftime("%Y-%m-%d %H:%M")}</div>
<h2>一、总览</h2><div class="cards">{"".join(cards)}</div>
<h2>二、分档结果</h2>
<table><thead><tr><th>档位</th><th>题数</th><th>通过</th><th>失败</th><th>待复核</th><th>通过率</th></tr></thead><tbody>{tier_rows}</tbody></table>
<h2>三、dev / held-out</h2>
<table><thead><tr><th>split</th><th>题数</th><th>通过率</th><th>幻觉条数</th></tr></thead><tbody>{split_rows}</tbody></table>
{compare_html}
<h2>四、逐题明细</h2>
<table><thead><tr><th>ID</th><th>档位</th><th>split</th><th>问题</th><th>结论</th><th>判定依据</th><th>编造/违规</th><th>意图</th><th>工具</th><th>耗时</th><th>首字</th><th>护栏</th><th>直发分</th></tr></thead><tbody>{detail_rows}</tbody></table>
<h2>五、失败 / 待复核用例</h2>{fail_cards}
<div class="note"><b>指标说明与局限</b><br>
1. 规则层是主判分：事实题看关键信息命中与禁用正则；不可答/对抗/范围外题看是否合规拒答或限定。<br>
2. 检索指标来自 trace 中的证据来源与 gold_keywords；context precision 为粗粒度关键词命中。<br>
3. 可直发率来自同模型 LLM rubric（deepseek-flash 自评，存在自我偏好与冗长偏置），仅作辅助参考，不替代人工复核。<br>
4. 样本 80 条、单次生成，结论只适用于本评测集；所有 100% 均限定在此范围内。<br>
5. 报价题由确定性计算器输出，数字正确性由单元测试保证；LLM 仅负责参数抽取。<br>
6. 回答可用性：默认 answer_mode=concise；平均长度按原始字符统计；可直发率来自同模型 rubric，存在自评偏差，仅作辅助参考；首字延迟为单机单次测量，受网络波动影响。</div>
</div></body></html>'''
    out.write_text(html, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=str(EVAL_DIR / "eval_set_v3.json"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--tier", default="")
    ap.add_argument("--ids", default="")
    ap.add_argument("--split", default="")
    ap.add_argument("--no-llm-judge", action="store_true")
    ap.add_argument("--gate", action="store_true")
    ap.add_argument("--baseline", default=str(EVAL_DIR / "baseline_v3.json"))
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--out", default=str(EVAL_DIR / "results_v3.json"))
    ap.add_argument("--report", default=str(EVAL_DIR / "report_v3.html"))
    args = ap.parse_args()

    data = json.loads(Path(args.set).read_text(encoding="utf-8"))
    items = data["items"]
    if args.tier:
        items = [i for i in items if i["tier"] == args.tier]
    if args.ids:
        wanted = set(args.ids.split(","))
        items = [i for i in items if i["id"] in wanted]
    if args.split:
        items = [i for i in items if i.get("split") == args.split]
    if args.limit:
        items = items[: args.limit]
    if not items:
        print("没有匹配的评测用例", flush=True)
        sys.exit(2)

    use_llm = not args.no_llm_judge
    print(f"开始评测 v3：{len(items)} 条，模型 {config.LLM_MODEL}，LLM rubric={'开' if use_llm else '关'}", flush=True)
    results = []
    t_start = time.time()
    for i, item in enumerate(items, 1):
        r = run_one(item, use_llm_judge=use_llm)
        results.append(r)
        lj = r.get("llm_judge") or {}
        print(f"[{i}/{len(items)}] {r['id']:5s} {r['tier']:6s} {r['verdict']:6s} {r['elapsed']:5.1f}s "
              f"ttft={r['ttft']} 工具={','.join(r['actions']) or '-'} 护栏={r['guardrail_action']} "
              f"直发={lj.get('direct_sendable', '-')} | {r['reason'][:52]}", flush=True)

    summary = summarize(results)
    out = {"summary": summary, "results": results,
           "meta": {"model": config.LLM_MODEL, "set": args.set, "n": len(results),
                    "llm_judge": use_llm, "time": time.strftime("%Y-%m-%d %H:%M:%S")}}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    build_report(summary, results, Path(args.report))

    print("\n===== 汇总 =====", flush=True)
    for k, v in summary.items():
        if k != "tier_stats":
            print(f"{k}: {v}", flush=True)
    print("分档:", json.dumps(summary["tier_stats"], ensure_ascii=False), flush=True)
    print(f"\n总耗时 {time.time()-t_start:.0f}s，结果: {args.out}，报告: {args.report}", flush=True)

    if args.update_baseline:
        write_baseline(out, Path(args.baseline), Path(args.out))
        print(f"基线已写入 {args.baseline}", flush=True)

    if args.gate:
        bp = Path(args.baseline)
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
