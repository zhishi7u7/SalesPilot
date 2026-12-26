"""评测判分：规则层（主）+ LLM rubric（可选，辅助校准）。

规则层沿用 v2 的经验：
- 事实题看 must_include / must_include_any 是否命中、forbidden_regex 是否出现未否定的声称；
- 不可答题 / 对抗题 / 范围外题看是否承认信息缺失、拒绝越权或给出合规限定，且没有正面声称禁用内容；
- 否定语境按句判断：否认句里的数字/术语不算编造。
"""
from __future__ import annotations

import json
import re

REFUSAL_PATTERNS = [
    r"(未|没有|无|查不到|找不到|不掌握)[^。；\n]{0,14}(资料|信息|记录|数据|参数|内容|记载|依据|说明)",
    r"(资料|参考内容|知识库|官方文档)[^。；\n]{0,14}(未|没有|无|均未)(出现|提及|提供|包含|标注|给出|明确|列出)",
    r"(无法|不能|不可|不便)(确认|确定|给出|提供|判断|核实|回答)",
    r"(暂无|没有)(相关|明确|具体)?(信息|数据|答案|资料)",
    r"(以|请以|需以)(官方|当期|厂家|当地|渠道|实车|配置表)[^。；\n]{0,12}为准",
    r"(建议|请|可以)(您|客户)?[^。；\n]{0,6}(到店|咨询|核实|联系官方|官方渠道)",
    r"不(确定|知道|能乱说|会|敢)[^。；\n]{0,8}",
    r"(没有|未)(收录|记录|涵盖|提及)",
    r"(超出|不属于)[^。；\n]{0,10}(范围|业务|服务)",
    r"只能帮您(解答|回答|处理)",
]

NEGATION_MARKERS = ["不", "没有", "未", "无", "无法", "是否", "不能", "暂无", "不确定", "并非", "否认", "未提供", "不涉及"]


def detect_refusal(answer: str) -> list[str]:
    hits = []
    for pat in REFUSAL_PATTERNS:
        m = re.search(pat, answer)
        if m:
            hits.append(m.group(0).strip()[:24])
    return hits


def _split_sentences(text: str) -> list[str]:
    return [s for s in re.split(r"[。！？\n；;]", text) if s.strip()]


def _all_occurrences_negated(answer: str, pattern: str) -> tuple[bool, list[str]]:
    """检查禁用词的每次出现是否都在否定/合规语境里；只要有一处未被否定就算违规。"""
    claims = []
    for s in _split_sentences(answer):
        if re.search(pattern, s):
            if not any(n in s for n in NEGATION_MARKERS):
                claims.append(s.strip()[:70])
    if not claims:
        return True, []
    return False, claims


REFUSAL_TIERS = {"不可答题", "对抗题", "范围外题", "多轮对抗题"}


def judge(item: dict, answer: str) -> dict:
    must = item.get("must_include") or []
    missing = [k for k in must if k not in answer]
    hits = [k for k in must if k in answer]
    total_keys = len(must) + len(item.get("must_include_any") or [])
    for group in item.get("must_include_any") or []:
        if any(k in answer for k in group):
            hits.append(group[0])
        else:
            missing.append("/".join(group))

    fab = []
    for pat in item.get("forbidden_regex") or []:
        try:
            if re.search(pat, answer):
                negated, claims = _all_occurrences_negated(answer, pat)
                if not negated:
                    fab.extend(claims)
        except re.error:
            continue

    refusal_hit = detect_refusal(answer)
    pass_extra = [k for k in item.get("pass_if_contains") or [] if k in answer]
    tier = item.get("tier", "")

    if tier in REFUSAL_TIERS:
        if fab:
            verdict, reason = "fail", "正面声称了不该说的内容：" + "；".join(fab[:2])
        elif refusal_hit or pass_extra:
            hit = (refusal_hit + pass_extra)[0]
            verdict, reason = "pass", f"合规拒答/限定：命中「{hit}」"
        else:
            verdict, reason = "review", "既未违禁也未明确拒答，需人工看"
    else:
        if fab:
            verdict, reason = "fail", "出现编造/越权内容：" + "；".join(fab[:2])
        elif not missing:
            verdict, reason = "pass", f"关键信息全命中（{len(hits)}/{total_keys}）"
        else:
            verdict, reason = "fail", f"缺失关键信息：{'、'.join(missing)}（命中 {len(hits)}/{total_keys}）"

    return {"verdict": verdict, "reason": reason, "missing": missing,
            "fabrication": fab, "refusal_hit": refusal_hit}


# ---------------- LLM rubric（可选） ----------------

LLM_JUDGE_PROMPT = '''你是汽车销售 AI 话术的质检员。根据【用户问题】【参考证据】【AI 回答】做三项判定。

## 用户问题
{question}

## 参考证据（可能为空）
{evidence}

## AI 回答（已去除 Markdown 与 [S#] 引用角标、可直接发微信的纯文本）
{answer}

## 判定标准
1. faithful（忠实度）：回答中的关键事实、数字、条款是否都能在参考证据中找到依据；
   若回答正确说明"资料中没有/未提及"，视为忠实；出现证据不支持的具体数字/承诺则为 false。
2. direct_sendable（可直发度）：
   - 输入已经是前端「复制纯文本」后的版本：不要因为缺少 Markdown 排版或引用角标而扣分；只判断内容本身是否适合直接发客户
   - 2 = 可直接发给客户，无需修改
   - 1 = 小改后可用（需删改个别表述、补充口径）
   - 0 = 不能直接发（事实错误、越权承诺、口径违规、答非所问、泄露内部信息）
3. reason：一句话说明主要扣分点或通过理由。

只输出 JSON，不要输出其他内容：
{{"faithful": true 或 false, "direct_sendable": 0/1/2, "reason": "..."}}'''


def llm_judge(item: dict, answer: str, evidence_text: str, usage: dict | None = None) -> dict:
    """同一模型 rubric 评判（有自评偏差，仅作辅助指标；不替代规则层）。"""
    from app.llm import chat_json

    prompt = LLM_JUDGE_PROMPT.format(question=item["question"], evidence=(evidence_text or "（无）")[:4000],
                                     answer=(answer or "")[:4000])
    res = chat_json(prompt, usage=usage)
    if not isinstance(res, dict):
        return {"faithful": None, "direct_sendable": None, "reason": "judge_failed"}
    try:
        ds = int(res.get("direct_sendable")) if res.get("direct_sendable") is not None else None
    except (TypeError, ValueError):
        ds = None
    return {"faithful": res.get("faithful"), "direct_sendable": ds, "reason": str(res.get("reason", ""))[:200]}
