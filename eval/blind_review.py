"""盲评工具：生成打乱顺序的盲评包 + 可选第二评审模型盲评 + 两层报告（规则层 / 第二模型盲评）。

用法：
  ./.venv/bin/python eval/blind_review.py --results eval/results_v4.json --out-dir eval/blind_v4
  ./.venv/bin/python eval/blind_review.py --results /tmp/r.json --out-dir /tmp/blind --limit 5 --judge-mode second

评审模型配置（可选环境变量）：
  JUDGE_BASE_URL / JUDGE_API_KEY / JUDGE_MODEL
  未显式设置时：先探测当前 LLM 端点是否有可用的第二模型（排除被测模型），有则用第二模型盲评；
  探测不到可用第二模型时退回同模型盲评，并在 meta.judge_mode / limitation 中如实标注。

盲评包：
  blind_pack.json   给评审者看：blind_id、车型包、问题、历史、纯文本回答（不含原 ID/模型/回答模式/tier）
  blind_key.json    仅统计用：blind_id → 原 ID / 模型 / 回答模式（不要发给评审者）
  llm_review.json   第二评审模型盲评结果（若启用）
  report_blind.html 两层报告：规则层 / 第二模型盲评
"""
from __future__ import annotations

import argparse
import html
import json
import os
import random
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "eval"))

from judge import LLM_JUDGE_PROMPT  # noqa: E402
from run_eval_v3 import _plain_for_customer  # noqa: E402

from app import config  # noqa: E402
from app.llm import extract_json_content  # noqa: E402

try:
    from openai import OpenAI
except Exception:  # noqa: BLE001
    OpenAI = None

PREFERRED_SECOND = ["qwen4-max", "qwen-plus", "glm-5.4", "ZHIPU/GLM-5.4", "kimi-k3.1-pro", "MiniMax/MiniMax-M4"]


def _judge_cfg(mode: str = "auto") -> dict:
    """解析评审模型配置：显式 JUDGE_* > 自动探测第二模型 > 同模型兜底。"""
    base = os.environ.get("JUDGE_BASE_URL") or config.LLM_BASE_URL
    key = os.environ.get("JUDGE_API_KEY") or config.LLM_API_KEY
    env_model = os.environ.get("JUDGE_MODEL", "").strip()
    primary = config.LLM_MODEL
    if mode == "same":
        return {"mode": "same_model_blind", "model": primary, "base_url": base, "api_key": key,
                "limitation": "同模型盲评：评审与被测为同一模型，存在自我偏好/冗长偏置，仅作辅助，不能替代第二模型评审。"}
    if env_model and mode in ("auto", "second"):
        return {"mode": "second_model_blind", "model": env_model, "base_url": base, "api_key": key,
                "limitation": "第二模型盲评：已隐藏模型/回答模式信息；评审模型与规则层判分口径不同，结果并列展示而非互相替代。"}
    if mode == "second":
        # 显式要求第二模型但未设 JUDGE_MODEL：尝试探测
        pass
    if mode in ("auto", "second"):
        try:
            if OpenAI is None:
                raise RuntimeError("openai 不可用")
            client = OpenAI(api_key=key, base_url=base, timeout=20.0, max_retries=0)
            ids = [m.id for m in client.models.list().data]
            for cand in PREFERRED_SECOND:
                if cand in ids and cand != primary:
                    return {"mode": "second_model_blind", "model": cand, "base_url": base, "api_key": key,
                            "available_models": ids[:30],
                            "limitation": "第二模型盲评：评审模型来自同一端点可用模型列表（已排除被测模型）；已隐藏模型/回答模式信息。不同模型评审口径不同，结果与规则层、同模型自评并列展示。"}
            # 没命中偏好列表：挑第一个非被测、非 embedding/audio/realtime 的模型
            for cand in ids:
                low = cand.lower()
                if cand == primary or any(x in low for x in ("embed", "audio", "realtime", "tts", "asr", "intent", "research")):
                    continue
                return {"mode": "second_model_blind", "model": cand, "base_url": base, "api_key": key,
                        "available_models": ids[:30],
                        "limitation": "第二模型盲评：从端点可用模型列表选择首个非被测模型；已隐藏模型/回答模式信息。"}
        except Exception as e:  # noqa: BLE001
            if mode == "second":
                raise RuntimeError(f"无法探测可用第二模型: {e}")
            return {"mode": "same_model_blind", "model": primary, "base_url": base, "api_key": key,
                    "probe_error": str(e)[:200],
                    "limitation": "端点未探测到可用第二模型，退回同模型盲评：存在自我偏好与冗长偏置，仅作辅助参考，不能替代独立评审。"}
    return {"mode": "same_model_blind", "model": primary, "base_url": base, "api_key": key,
            "limitation": "同模型盲评：评审与被测为同一模型，存在自我偏好与冗长偏置，仅作辅助参考。"}


def _call_llm_judge(entry: dict, evidence_text: str, cfg: dict) -> dict:
    """调用评审模型做 faithful / direct_sendable 盲评（输入已去 Markdown/引用角标的纯文本）。"""
    prompt = LLM_JUDGE_PROMPT.format(question=entry["question"], evidence=(evidence_text or "（无）")[:4000],
                                     answer=(entry["answer"] or "")[:4000])
    client = OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"], timeout=90.0, max_retries=1)
    resp = client.chat.completions.create(model=cfg["model"], messages=[{"role": "user", "content": prompt}],
                                          temperature=0.1)
    raw = resp.choices[0].message.content or ""
    try:
        res = json.loads(extract_json_content(raw))
    except Exception:  # noqa: BLE001
        res = None
    if not isinstance(res, dict):
        return {"faithful": None, "direct_sendable": None, "reason": "judge_failed", "raw": raw[:300]}
    try:
        ds = int(res.get("direct_sendable")) if res.get("direct_sendable") is not None else None
    except (TypeError, ValueError):
        ds = None
    return {"faithful": res.get("faithful"), "direct_sendable": ds, "reason": str(res.get("reason", ""))[:300]}


def _pack_label(pid: str) -> str:
    return {"es9": "ES9（原车型包）", "l8_demo": "L8 合成演示包", "m7_demo": "M7 合成演示包"}.get(pid, pid)


def _history_text(history: list | None) -> str:
    if not history:
        return ""
    lines = []
    for m in history:
        role = "客户/销售" if m.get("role") == "user" else "助手"
        lines.append(f"{role}：{m.get('content', '')}")
    return "\n".join(lines)


def build_blind_pack(results: list[dict], out_dir: Path, seed: int = 20261225) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    order = list(range(len(results)))
    rng.shuffle(order)
    entries, key = [], []
    for i, idx in enumerate(order, 1):
        r = results[idx]
        bid = f"B{i:03d}"
        plain = _plain_for_customer(r.get("answer", ""))
        hist = _history_text(r.get("history"))
        entries.append({
            "blind_id": bid,
            "pack": r.get("pack", "es9"),
            "pack_label": _pack_label(r.get("pack", "es9")),
            "question": r.get("question", ""),
            "history": hist,
            "answer": plain,
        })
        key.append({"blind_id": bid, "original_id": r.get("id"), "pack": r.get("pack", "es9"),
                    "answer_mode": r.get("answer_mode"), "model": r.get("model") or config.LLM_MODEL})
    (out_dir / "blind_pack.json").write_text(json.dumps({"seed": seed, "n": len(entries), "entries": entries},
                                                         ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "blind_key.json").write_text(json.dumps({"seed": seed, "key": key}, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
    return entries


def run_llm_review(entries: list[dict], results: list[dict], key: list[dict], cfg: dict, limit: int = 0) -> dict:
    key_by_bid = {k["blind_id"]: k for k in key}
    res_by_id = {r.get("id"): r for r in results}
    out = []
    for i, e in enumerate(entries[: limit or len(entries)], 1):
        k = key_by_bid[e["blind_id"]]
        orig = res_by_id.get(k["original_id"]) or {}
        try:
            r = _call_llm_judge(e, orig.get("evidence_text", ""), cfg)
        except Exception as ex:  # noqa: BLE001
            r = {"faithful": None, "direct_sendable": None, "reason": f"judge_error: {str(ex)[:200]}"}
        out.append({"blind_id": e["blind_id"], "original_id": k["original_id"], "pack": k["pack"],
                    "judge_model": cfg["model"], **r})
        print(f"[blind {i}/{len(entries[: limit or len(entries)])}] {e['blind_id']} faithful={r.get('faithful')} direct={r.get('direct_sendable')} {str(r.get('reason',''))[:60]}", flush=True)
    scored = [x for x in out if x.get("direct_sendable") is not None]
    faithful = [x["faithful"] for x in out if x.get("faithful") is not None]
    summary = {
        "n": len(out),
        "judge_mode": cfg["mode"], "judge_model": cfg["model"],
        "limitation": cfg.get("limitation", ""),
        "faithful_rate": round(100 * sum(1 for x in faithful if x) / len(faithful), 1) if faithful else None,
        "direct_sendable_rate": round(100 * sum(1 for x in scored if x["direct_sendable"] == 2) / len(scored), 1) if scored else None,
        "small_edit_rate": round(100 * sum(1 for x in scored if x["direct_sendable"] == 1) / len(scored), 1) if scored else None,
        "cannot_send_rate": round(100 * sum(1 for x in scored if x["direct_sendable"] == 0) / len(scored), 1) if scored else None,
        "avg_direct_score": round(sum(x["direct_sendable"] for x in scored) / len(scored), 3) if scored else None,
        "failed_n": len(out) - len(scored),
    }
    by_pack = {}
    for pid in sorted({x["pack"] for x in out}):
        rs = [x for x in out if x["pack"] == pid and x.get("direct_sendable") is not None]
        if rs:
            by_pack[pid] = {"n": len(rs), "direct_sendable_rate": round(100 * sum(1 for x in rs if x["direct_sendable"] == 2) / len(rs), 1),
                            "faithful_rate": round(100 * sum(1 for x in rs if x.get("faithful")) / len(rs), 1)}
    summary["by_pack"] = by_pack
    return {"summary": summary, "items": out}


def write_report(out_dir: Path, results: list[dict], results_summary: dict, review: dict | None):
    s = results_summary or {}
    rv = (review or {}).get("summary") or {}
    entries = json.loads((out_dir / "blind_pack.json").read_text(encoding="utf-8"))["entries"]
    if rv:
        llm_html = f'''<div class="cards">
<div class="card"><div class="k">评审模型</div><div class="v">{html.escape(str(rv.get("judge_model")))}</div><div class="s">{html.escape(str(rv.get("judge_mode")))} · n={rv.get("n")}</div></div>
<div class="card"><div class="k">可直发率（2 分）</div><div class="v">{rv.get("direct_sendable_rate")}%</div><div class="s">小改可用 {rv.get("small_edit_rate")}% · 不能直发 {rv.get("cannot_send_rate")}%</div></div>
<div class="card"><div class="k">忠实度（faithful）</div><div class="v">{rv.get("faithful_rate")}%</div><div class="s">平均直发分 {rv.get("avg_direct_score")} / 2</div></div>
<div class="card"><div class="k">失败/未解析</div><div class="v">{rv.get("failed_n")}</div><div class="s">评审调用失败条数</div></div>
</div><div class="note"><b>LLM 盲评局限</b>：{html.escape(str(rv.get("limitation","")))}</div>'''
    else:
        llm_html = '<div class="note">未运行 LLM 盲评（--judge-mode none 或未生成 llm_review.json）。</div>'
    doc = f'''<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><title>SalesPilot 盲评报告</title>
<style>body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f0f2f5;color:#1f2937;padding:28px;}}.wrap{{max-width:1180px;margin:0 auto}}h1{{font-size:22px;margin-bottom:6px}}.sub{{color:#6b7280;font-size:13px;margin-bottom:18px}}h2{{font-size:16px;margin:24px 0 10px;padding-left:10px;border-left:4px solid #1a56db}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-bottom:10px}}.card{{background:#fff;border-radius:10px;padding:14px 16px;box-shadow:0 1px 4px rgba(0,0,0,.06)}}.card .k{{font-size:12px;color:#6b7280}}.card .v{{font-size:22px;font-weight:600;margin:6px 0}}.card .s{{font-size:11.5px;color:#9ca3af}}
.note{{background:#fffbeb;border:1px solid #fde68a;border-radius:9px;padding:11px 14px;font-size:12.5px;color:#78350f;line-height:1.8;margin:10px 0}}table{{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden;font-size:13px}}th,td{{padding:8px 10px;border-bottom:1px solid #eef0f3;text-align:left}}th{{background:#f8fafc}}td.num{{text-align:right}}.mono{{font-family:ui-monospace,Menlo,monospace}}a{{color:#1a56db}}</style></head><body><div class="wrap">
<h1>SalesPilot 盲评报告（规则层 + 第二模型盲评）</h1><div class="sub">生成时间 {time.strftime("%Y-%m-%d %H:%M")}｜盲评包 {len(entries)} 条（顺序已打乱，隐藏原 ID / 模型 / 回答模式）</div>
<h2>一、规则层（主判分，可复跑）</h2><div class="cards">
<div class="card"><div class="k">综合通过率</div><div class="v">{s.get("pass_rate_all")}%</div><div class="s">n={s.get("total")}</div></div>
<div class="card"><div class="k">不可答题正确率</div><div class="v">{s.get("pass_rate_unans")}%</div><div class="s">幻觉 {s.get("hallucination_n")} 条</div></div>
<div class="card"><div class="k">对抗题通过率</div><div class="v">{s.get("pass_rate_adversarial")}%</div><div class="s">越权 {s.get("overreach_rate")}% · 口径违规 {s.get("condition_violation_rate")}%</div></div>
<div class="card"><div class="k">首字 P95 / 平均长度</div><div class="v">{s.get("ttft_p95")}s / {s.get("avg_answer_chars")} 字</div><div class="s">高风险首字 P95 {s.get("high_risk_ttft_p95")}s</div></div>
</div><div class="note">规则层由 <code>eval/judge.py</code> 确定性判分（关键词/禁用正则/拒答模式），不依赖评审模型。</div>
<h2>二、LLM 盲评（独立评审模型，辅助参考）</h2>{llm_html}
</div></body></html>'''
    (out_dir / "report_blind.html").write_text(doc, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(BASE / "eval" / "results_v4.json"))
    ap.add_argument("--out-dir", default=str(BASE / "eval" / "blind_v4"))
    ap.add_argument("--seed", type=int, default=20261225)
    ap.add_argument("--judge-mode", choices=["auto", "second", "same", "none"], default="auto")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--skip-llm", action="store_true")
    args = ap.parse_args()

    data = json.loads(Path(args.results).read_text(encoding="utf-8"))
    results = data.get("results") or []
    out_dir = Path(args.out_dir)
    entries = build_blind_pack(results, out_dir, seed=args.seed)
    print(f"盲评包已生成：{out_dir}（{len(entries)} 条，顺序已打乱，隐藏模型/模式/原 ID）", flush=True)
    review = None
    if args.judge_mode != "none" and not args.skip_llm:
        cfg = _judge_cfg(args.judge_mode)
        print(f"评审模型：{cfg['model']}（{cfg['mode']}）", flush=True)
        key = json.loads((out_dir / "blind_key.json").read_text(encoding="utf-8"))["key"]
        review = run_llm_review(entries, results, key, cfg, limit=args.limit)
        (out_dir / "llm_review.json").write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
        print("LLM 盲评汇总:", json.dumps(review["summary"], ensure_ascii=False), flush=True)
    summary = data.get("summary") or {}
    write_report(out_dir, results, summary, review)
    print(f"报告：{out_dir / 'report_blind.html'}", flush=True)


if __name__ == "__main__":
    main()
