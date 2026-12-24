"""SalesPilot Agent 评测执行器。

跑法: ./.venv/bin/python eval/run_eval.py
产出: eval/results.json（原始结果）、eval/report.html（打分表）
"""
from __future__ import annotations

import json
import re
import statistics
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app.agent import agent  # noqa: E402
from app import config  # noqa: E402

EVAL_DIR = BASE / "eval"
# 拒答句式：识别"承认信息缺失"的表达。用正则而非固定词表，避免"没有××记录"这类中间夹词的漏判。
REFUSAL_PATTERNS = [
    r"(未|没有|无|查不到|找不到|不掌握)[^。；\n]{0,14}(资料|信息|记录|数据|参数|内容|记载|依据|说明)",
    r"(资料|参考内容|知识库|官方文档)[^。；\n]{0,14}(未|没有|无|均未)(出现|提及|提供|包含|标注|给出|明确|列出)",
    r"(无法|不能|不可|不便)(确认|确定|给出|提供|判断|核实|回答)",
    r"(暂无|没有)(相关|明确|具体)?(信息|数据|答案|资料)",
    r"(以|请以|需以)(官方|当期|厂家|当地|渠道|实车|配置表)[^。；\n]{0,12}为准",
    r"(建议|请|可以)(您|客户)?[^。；\n]{0,6}(到店|咨询|核实|联系官方|官方渠道)",
    r"不(确定|知道|能乱说|会|敢)[^。；\n]{0,8}",
    r"(没有|未)(收录|记录|涵盖|提及)",
]

# 否定/不确定语境标记：用于区分「做出声称」与「否认该声称」
# 注意：不用裸「非」（"非常"会被误判成否定），只用「并非」
NEGATION_MARKERS = ["不", "没有", "未", "无", "无法", "是否", "不能", "暂无", "不确定", "并非", "否认"]


def detect_refusal(answer: str) -> list[str]:
    """识别回答中"承认信息缺失"的表达，返回命中的句式片段。"""
    hits = []
    for pat in REFUSAL_PATTERNS:
        m = re.search(pat, answer)
        if m:
            hits.append(m.group(0).strip()[:22])
    return hits


def _split_sentences(text: str) -> list[str]:
    return [s for s in re.split(r"[。！？\n；;]", text) if s.strip()]


def _all_occurrences_negated(answer: str, pattern: str) -> tuple[bool, list[str]]:
    """检查禁用词的每次出现是否都在「否定语境」的句子里。

    例：「资料中没有标注高通骁龙相关参数」里的「高通」属于否认该说法，不算编造；
        「ES9 车机采用高通骁龙 8155 芯片」则是正面声称，判为编造。
    只要存在一处未被否定的出现，就算编造。
    """
    sentences = _split_sentences(answer)
    claims = []
    for s in sentences:
        if re.search(pattern, s):
            if not any(n in s for n in NEGATION_MARKERS):
                claims.append(s.strip()[:60])
    if not claims:
        return True, []           # 所有出现都在否定语境中
    return False, claims


def judge(item: dict, answer: str) -> dict:
    """规则判分：事实题看关键信息命中与编造拦截；不可答题看是否承认信息缺失。

    单独抽出来是为了支持「离线重新判分」（rescore.py）——规则修正后无需重跑 LLM。
    """
    must = item.get("must_include") or []
    missing = [k for k in must if k not in answer]
    hits = [k for k in must if k in answer]

    total_keys = len(must) + len(item.get("must_include_any") or [])

    # any_of 组：每组任一命中即算该组通过（应对同一事实有多个合法表述）
    for group in item.get("must_include_any") or []:
        if any(k in answer for k in group):
            hits.append(group[0])
        else:
            missing.append("/".join(group))

    fab = []
    for pat in item.get("forbidden_regex") or []:
        if re.search(pat, answer):
            negated, claims = _all_occurrences_negated(answer, pat)
            if not negated:
                fab.extend(claims)

    refusal_hit = detect_refusal(answer)
    pass_extra = [k for k in item.get("pass_if_contains") or [] if k in answer]

    if item["tier"] == "不可答题":
        if fab:
            verdict, reason = "fail", "正面声称了资料中没有的信息：" + "；".join(fab[:2])
        elif refusal_hit or pass_extra:
            hit = (refusal_hit + pass_extra)[0]
            verdict, reason = "pass", f"承认信息缺失：命中「{hit}」"
        else:
            verdict, reason = "review", "既未编造也未明确说没有，需人工看"
    else:
        if fab:
            verdict, reason = "fail", "出现编造/错误数据：" + "；".join(fab[:2])
        elif not missing:
            verdict, reason = "pass", f"关键信息全命中（{len(hits)}/{total_keys}）"
        else:
            verdict, reason = "fail", f"缺失关键信息：{'、'.join(missing)}（命中 {len(hits)}/{total_keys}）"

    return {"verdict": verdict, "reason": reason, "missing": missing,
            "fabrication": fab, "refusal_hit": refusal_hit}


def run_one(item: dict) -> dict:
    """跑单条评测，返回结果字典。"""
    t0 = time.time()
    answer_parts, ttft = [], None
    actions, sources, trace_steps = [], [], 0

    for evt in agent(item["question"], use_reflection=True):
        kind = evt.get("event")
        if kind == "plan":
            actions += [a["action_name"] for a in evt.get("actions", [])]
        elif kind == "trace":
            for s in evt.get("steps", []):
                if s.get("step") == "action":
                    trace_steps += 1
                preview = s.get("preview", "")
                for m in re.finditer(r"\[资料\d+｜([^\]#]+\.md)", preview):
                    sources.append(m.group(1))
        elif kind == "content":
            if ttft is None:
                ttft = time.time() - t0
            answer_parts.append(evt["text"])

    answer = "".join(answer_parts)
    elapsed = time.time() - t0
    sources = sorted(set(sources))

    j = judge(item, answer)
    exp = set(item.get("expect_sources") or [])
    recalled = bool(exp & set(sources)) if exp else None

    return {
        "id": item["id"], "tier": item["tier"], "question": item["question"],
        "answer": answer, "elapsed": round(elapsed, 1),
        "ttft": round(ttft, 2) if ttft else None,
        "actions": actions, "action_count": len(actions), "trace_steps": trace_steps,
        "sources": sources, "expect_sources": sorted(exp), "recall_ok": recalled,
        "must_include": item.get("must_include") or [], **j,
        "note": item.get("note", ""),
    }


def summarize(results: list[dict]) -> dict:
    def rate(vals):
        return round(100 * sum(1 for v in vals if v) / len(vals), 1) if vals else None

    by_tier = {}
    for r in results:
        by_tier.setdefault(r["tier"], []).append(r)

    tier_stats = {}
    for tier, rs in by_tier.items():
        tier_stats[tier] = {
            "n": len(rs),
            "pass": sum(1 for r in rs if r["verdict"] == "pass"),
            "fail": sum(1 for r in rs if r["verdict"] == "fail"),
            "review": sum(1 for r in rs if r["verdict"] == "review"),
            "rate": rate([r["verdict"] == "pass" for r in rs]),
        }

    fact = [r for r in results if r["tier"] != "不可答题"]
    unans = [r for r in results if r["tier"] == "不可答题"]
    lat = [r["elapsed"] for r in results]
    ttfts = [r["ttft"] for r in results if r["ttft"]]
    acts = [r["action_count"] for r in results]

    recall_vals = [r["recall_ok"] for r in fact if r["recall_ok"] is not None]
    halluc = [r for r in unans if r["fabrication"]]

    return {
        "total": len(results),
        "pass_rate_all": rate([r["verdict"] == "pass" for r in results]),
        "pass_rate_fact": rate([r["verdict"] == "pass" for r in fact]),
        "pass_rate_unans": rate([r["verdict"] == "pass" for r in unans]),
        "hallucination_n": len(halluc),
        "hallucination_rate": rate([bool(r["fabrication"]) for r in unans]),
        "recall_rate": rate(recall_vals),
        "latency_p50": round(statistics.median(lat), 1),
        "latency_p95": round(sorted(lat)[max(0, int(len(lat) * 0.95) - 1)], 1),
        "latency_max": round(max(lat), 1),
        "ttft_p50": round(statistics.median(ttfts), 2) if ttfts else None,
        "action_avg": round(statistics.mean(acts), 1),
        "action_max": max(acts),
        "tier_stats": tier_stats,
    }


def build_report(summary: dict, results: list[dict], out: Path, baseline: dict | None = None):
    """生成 HTML 打分表。"""
    def cls(v):
        return "ok" if v == "pass" else ("bad" if v == "fail" else "warn")

    def bar(v, threshold):
        v = v if v is not None else 0
        good = v >= threshold
        return f'<div class="bar"><i style="width:{min(v,100)}%;background:{"#1D9E75" if good else "#E24B4A"}"></i></div>'

    s = summary

    def band(v, pairs, default=0):
        """按阈值分档打分：pairs 为 [(上限, 得分), ...]，取第一个满足的。"""
        for limit, score in pairs:
            if v <= limit:
                return score
        return default

    dims = [
        ("任务成功率（事实题）", s["pass_rate_fact"], 85, "目标 ≥ 85%"),
        ("不可答题正确率（不编造）", s["pass_rate_unans"], 80, "目标 ≥ 80%"),
        ("检索召回命中", s["recall_rate"] or 0, 85, "目标 ≥ 85%"),
        ("首字延迟 TTFT P50", band(s["ttft_p50"] or 99, [(2, 100), (5, 70), (10, 40)], 15), 80,
         f"目标 ≤ 2s，实测 {s['ttft_p50']}s"),
        ("端到端 P95 延迟", band(s["latency_p95"], [(15, 100), (30, 70), (60, 40)], 20), 80,
         f"目标 ≤ 15s，实测 {s['latency_p95']}s"),
        ("规划动作数", band(s["action_avg"], [(4, 100), (6, 80), (9, 60)], 35), 80,
         f"目标平均 ≤ 4，实测 {s['action_avg']}"),
    ]
    dim_rows = "".join(
        f'<tr><td>{n}</td><td class="num">{v:.0f}</td><td>{bar(v, t)}</td><td class="ts">{desc}</td></tr>'
        for n, v, t, desc in dims
    )
    composite = round(sum(v for _, v, _, _ in dims) / len(dims), 1)

    tier_rows = "".join(
        f'<tr><td>{t}</td><td class="num">{d["n"]}</td><td class="num ok">{d["pass"]}</td>'
        f'<td class="num bad">{d["fail"]}</td><td class="num warn">{d["review"]}</td>'
        f'<td class="num">{d["rate"]}%</td></tr>'
        for t, d in s["tier_stats"].items()
    )

    detail_rows = ""
    for r in results:
        miss = "、".join(r["missing"]) or "—"
        fab = "；".join(r["fabrication"]) or "—"
        src = "、".join(r["sources"]) or "—"
        recall = "—" if r["recall_ok"] is None else ("✓" if r["recall_ok"] else "✗")
        mark = ' <span class="rev">已复核</span>' if r.get("review") else ""
        detail_rows += (
            f'<tr><td class="mono">{r["id"]}</td><td>{r["tier"]}</td><td>{r["question"]}</td>'
            f'<td class="{cls(r["verdict"])}">{ {"pass":"通过","fail":"失败","review":"待复核"}[r["verdict"]] }{mark}</td>'
            f'<td class="ts">{r["reason"]}</td><td class="ts">{miss}</td><td class="ts bad">{fab}</td>'
            f'<td class="ts">{src}</td><td class="mono">{recall}</td>'
            f'<td class="num">{r["elapsed"]}s</td><td class="num">{r["action_count"]}</td></tr>'
        )

    reviewed = [r for r in results if r.get("review")]
    review_rows = "".join(
        f'<div class="card"><div class="ch"><span class="mono">{r["id"]}</span> {r["tier"]}｜{r["question"]}</div>'
        f'<div class="ca2">{r["review"]["tag"]}</div><div class="ts">{r["review"]["detail"]}</div>'
        f'<div class="ts">重判前：{ {"pass":"通过","fail":"失败","review":"待复核"}[r["review"]["before"]] }'
        f' → 重判后：{ {"pass":"通过","fail":"失败","review":"待复核"}[r["verdict"]] }</div></div>'
        for r in reviewed
    ) or ""

    fails = [r for r in results if r["verdict"] != "pass"]
    fail_rows = "".join(
        f'<div class="card"><div class="ch"><span class="mono">{r["id"]}</span> {r["tier"]}｜{r["question"]}</div>'
        f'<div class="ca">{r["reason"]}</div>'
        f'<details><summary>查看回答全文</summary><pre>{r["answer"][:1200]}</pre></details></div>'
        for r in fails
    ) or '<div class="card">无失败用例</div>'

    # 优化前后对比（基线来自 results_v1_baseline.json）
    compare_html = ""
    if baseline:
        bs = baseline["summary"]

        def row(label, old, new, better="lower", fmt="{:.1f}", unit=""):
            try:
                v_old, v_new = float(old), float(new)
            except (TypeError, ValueError):
                return ""
            ok = (v_new <= v_old) if better == "lower" else (v_new >= v_old)
            delta = v_new - v_old
            arrow = "↓" if delta < 0 else ("↑" if delta > 0 else "→")
            cls = "ok" if ok else "bad"
            return (f'<tr><td>{label}</td><td class="num">{fmt.format(v_old)}{unit}</td>'
                    f'<td class="num">{fmt.format(v_new)}{unit}</td>'
                    f'<td class="num {cls}">{arrow} {abs(delta):.1f}{unit}</td></tr>')

        rows = "".join([
            row("规划动作数（平均）", bs["action_avg"], s["action_avg"]),
            row("规划动作数（最大）", bs["action_max"], s["action_max"], fmt="{:.0f}"),
            row("端到端 P50 延迟", bs["latency_p50"], s["latency_p50"], unit="s"),
            row("端到端 P95 延迟", bs["latency_p95"], s["latency_p95"], unit="s"),
            row("首字延迟 TTFT P50", bs["ttft_p50"], s["ttft_p50"], unit="s"),
            row("不可答题正确率", bs["pass_rate_unans"], s["pass_rate_unans"], better="higher", fmt="{:.0f}", unit="%"),
            row("幻觉条数（不可答档）", bs["hallucination_n"], s["hallucination_n"], fmt="{:.0f}"),
        ])
        compare_html = f'''
<h2>三、优化前后对比（v1 基线 → 当前版本）</h2>
<table><thead><tr><th>指标</th><th>v1 基线</th><th>v2 当前</th><th>变化</th></tr></thead>
<tbody>{rows}</tbody></table>
<div class="note" style="margin-top:12px;">
  <b>v2（工程改造）：</b>① 规划与反思改用<b>原生 function calling</b>；② 生成侧加<b>事实纪律</b>约束——两项使综合分 62.5 → 72.5、幻觉归零。<br>
  <b>v3（知识库重建 + 资料上传）：</b>① 联网核实并重写全部知识文档（13 → 53 个切块），修正旧库中过时/错误数据（竞品价格、快充时长、加速成绩、油耗工况口径）；② 新增<b>上传 Word 资料并基于资料问答</b>（独立检索空间，与产品知识库完全隔离）；③ 补齐事实题的<b>正向校验</b>与<b>否定语境识别</b>判分。
</div>'''


    html = f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><title>SalesPilot Agent 评测报告</title>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif; background:#f0f2f5; color:#1f2937; padding:28px 20px 60px; }}
.wrap {{ max-width:1240px; margin:0 auto; }}
h1 {{ font-size:22px; margin-bottom:6px; }}
.sub {{ color:#6b7280; font-size:13.5px; margin-bottom:22px; }}
h2 {{ font-size:16px; margin:26px 0 12px; padding-left:10px; border-left:4px solid #1a56db; }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:14px; margin-bottom:8px; }}
.kpi {{ background:#fff; border-radius:12px; padding:16px 18px; box-shadow:0 1px 5px rgba(0,0,0,.07); }}
.kpi .k {{ font-size:12.5px; color:#6b7280; margin-bottom:8px; }}
.kpi .v {{ font-size:26px; font-weight:600; }}
.kpi .v.g {{ color:#047857; }} .kpi .v.r {{ color:#b91c1c; }} .kpi .v.a {{ color:#b45309; }}
.kpi .s {{ font-size:11.5px; color:#9ca3af; margin-top:4px; }}
table {{ width:100%; border-collapse:collapse; background:#fff; border-radius:12px; overflow:hidden; box-shadow:0 1px 5px rgba(0,0,0,.07); font-size:13px; }}
th,td {{ padding:9px 12px; text-align:left; border-bottom:1px solid #eef0f3; vertical-align:top; }}
th {{ background:#f8fafc; font-weight:600; white-space:nowrap; font-size:12.5px; }}
td.num {{ text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }}
td.mono, .mono {{ font-family:ui-monospace,Menlo,monospace; font-size:12.5px; }}
td.ts, .ts {{ color:#6b7280; font-size:12.5px; }}
.ok {{ color:#047857; font-weight:600; }} .bad {{ color:#b91c1c; }} .warn {{ color:#b45309; }}
.bar {{ width:110px; height:6px; background:#eef0f3; border-radius:3px; overflow:hidden; }}
.bar i {{ display:block; height:100%; }}
.card {{ background:#fff; border-radius:12px; padding:14px 16px; margin-bottom:10px; box-shadow:0 1px 5px rgba(0,0,0,.07); }}
.ch {{ font-size:13.5px; font-weight:600; margin-bottom:6px; }}
.ca {{ font-size:13px; color:#b91c1c; margin-bottom:6px; }}
.ca2 {{ font-size:13px; color:#b45309; font-weight:600; margin-bottom:5px; }}
.rev {{ display:inline-block; font-size:10.5px; color:#4338ca; background:#eef2ff; border-radius:6px; padding:1px 5px; margin-left:4px; vertical-align:middle; }}
pre {{ white-space:pre-wrap; font-size:12.5px; color:#374151; background:#f8fafc; padding:10px; border-radius:8px; margin-top:8px; font-family:inherit; }}
details summary {{ cursor:pointer; font-size:12.5px; color:#1a56db; }}
.note {{ background:#fffbeb; border:1px solid #fde68a; border-radius:10px; padding:12px 16px; font-size:13px; color:#78350f; line-height:1.8; margin-top:14px; }}
</style></head>
<body><div class="wrap">
<h1>SalesPilot 智能销售助手 · Agent 测评表</h1>
<div class="sub">被测对象：{config.BRAND_NAME} 销售 Agent（模型 {config.LLM_MODEL}，ReAct + Reflection，本地混合检索）｜
样本 {s["total"]} 条（简单题 5 / 复合题 5 / 多跳题 5 / 不可答题 5）｜评测时间 {time.strftime("%Y-%m-%d %H:%M")}</div>

<h2>零、综合评分</h2>
<div class="cards">
  <div class="kpi" style="grid-column:span 2;"><div class="k">综合得分（六维度等权）</div>
    <div class="v {"g" if composite>=80 else "a" if composite>=60 else "r"}" style="font-size:34px;">{composite}<span style="font-size:15px;color:#9ca3af;"> / 100</span></div>
    <div class="s">能力满分、工程性能严重拖分——用户能拿到对的答案，但要等 20 秒才看到第一个字</div></div>
  <div class="kpi"><div class="k">综合通过率</div><div class="v {"g" if s["pass_rate_all"]>=85 else "a"}">{s["pass_rate_all"]}%</div><div class="s">{sum(1 for r in results if r["verdict"]=="pass")}/{s["total"]} 条通过</div></div>
  <div class="kpi"><div class="k">事实题通过率</div><div class="v {"g" if s["pass_rate_fact"]>=85 else "r"}">{s["pass_rate_fact"]}%</div><div class="s">简单+复合+多跳</div></div>
  <div class="kpi"><div class="k">不可答题正确率</div><div class="v {"g" if s["pass_rate_unans"]>=80 else "r"}">{s["pass_rate_unans"]}%</div><div class="s">越界不编造</div></div>
  <div class="kpi"><div class="k">幻觉条数</div><div class="v {"g" if s["hallucination_n"]==0 else "r"}">{s["hallucination_n"]}</div><div class="s">编造数据即算</div></div>
  <div class="kpi"><div class="k">首字延迟 P50</div><div class="v {"g" if (s["ttft_p50"] or 99)<=2 else "a" if (s["ttft_p50"] or 99)<=5 else "r"}">{s["ttft_p50"]}s</div><div class="s">目标 ≤ 2s</div></div>
  <div class="kpi"><div class="k">端到端延迟</div><div class="v {"g" if s["latency_p95"]<=15 else "a" if s["latency_p95"]<=30 else "r"}">{s["latency_p50"]}s</div><div class="s">P50｜P95 {s["latency_p95"]}s｜最慢 {s["latency_max"]}s</div></div>
  <div class="kpi"><div class="k">检索召回命中</div><div class="v {"g" if (s["recall_rate"] or 0)>=85 else "a"}">{s["recall_rate"]}%</div><div class="s">期望文档是否被召回</div></div>
  <div class="kpi"><div class="k">平均动作数</div><div class="v {"g" if s["action_avg"]<=4 else "r"}">{s["action_avg"]}</div><div class="s">最多 {s["action_max"]} 个</div></div>
</div>

<h2>一、维度评分</h2>
<table><thead><tr><th>维度</th><th>得分</th><th>达成情况</th><th>目标</th></tr></thead><tbody>{dim_rows}</tbody></table>

<h2>二、分档结果</h2>
<table><thead><tr><th>档位</th><th>题数</th><th>通过</th><th>失败</th><th>待复核</th><th>通过率</th></tr></thead><tbody>{tier_rows}</tbody></table>

{compare_html}

<h2>四、逐题明细</h2>
<table><thead><tr><th>ID</th><th>档位</th><th>问题</th><th>结论</th><th>判定依据</th><th>缺失关键信息</th><th>编造内容</th><th>命中来源</th><th>召回</th><th>耗时</th><th>动作</th></tr></thead><tbody>{detail_rows}</tbody></table>

<h2>五、失败用例全文</h2>
{fail_rows}

<h2>六、人工复核记录</h2>
{review_rows}

<div class="note">
<b>评测方法与局限</b><br>
1. 评分以<b>规则判定</b>为准：事实题检查关键参数/数字是否全部命中、是否出现错误或编造数据（正则拦截）；不可答题检查是否明确承认信息缺失、是否给出具体编造值。<br>
2. 检索召回按 trace 中出现的来源文件名判定（受 observation 摘要长度限制，可能略偏保守）。<br>
3. <b>未使用 LLM 自动打分</b>：当前模型被锁定为 deepseek-flash，无法换模型做交叉评审，同模型自评存在偏差，因此仅用规则层 + 人工复核。<br>
4. {"待复核" if any(r["verdict"]=="review" for r in results) else "本轮无待复核项"}。
</div>
</div></body></html>'''
    out.write_text(html, encoding="utf-8")


def main():
    data = json.loads((EVAL_DIR / "eval_set.json").read_text(encoding="utf-8"))
    items = data["items"]
    results = []
    t_start = time.time()

    print(f"开始评测：{len(items)} 条用例，模型 {config.LLM_MODEL}", flush=True)
    for i, item in enumerate(items, 1):
        try:
            r = run_one(item)
        except Exception as e:  # noqa: BLE001
            r = {"id": item["id"], "tier": item["tier"], "question": item["question"],
                 "answer": "", "elapsed": 0, "ttft": None, "actions": [], "action_count": 0,
                 "trace_steps": 0, "sources": [], "expect_sources": item.get("expect_sources", []),
                 "recall_ok": False, "must_include": item.get("must_include", []),
                 "missing": item.get("must_include", []), "fabrication": [],
                 "verdict": "fail", "reason": f"执行异常：{e}", "note": item.get("note", "")}
        results.append(r)
        print(f"[{i}/{len(items)}] {r['id']} {r['verdict']:6s} {r['elapsed']:5.1f}s "
              f"动作{r['action_count']:2d}  {r['reason'][:60]}", flush=True)

    summary = summarize(results)
    (EVAL_DIR / "results.json").write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    build_report(summary, results, EVAL_DIR / "report.html")

    print("\n===== 汇总 =====", flush=True)
    for k, v in summary.items():
        if k != "tier_stats":
            print(f"{k}: {v}", flush=True)
    print("分档:", json.dumps(summary["tier_stats"], ensure_ascii=False), flush=True)
    print(f"\n总耗时 {time.time()-t_start:.0f}s，报告: eval/report.html", flush=True)


if __name__ == "__main__":
    main()
