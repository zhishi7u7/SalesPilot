"""智能销售 Agent：Router → 工具执行 → Reflection → 护栏流式生成。

v3 结构（单 Agent、有界循环）：
- Router（app/router.py）：寒暄 / 产品问答 / 报价 / 竞品对比 / 越界 五条路径；
- 工具层：kb_search（结构化证据 [S#]）、web_search（可选）、quote_calc（确定性报价）；
- Reflection：判断证据是否覆盖问题的关键点（rubric），不足则最多补搜一轮；
- 生成：证据编号注入 prompt，按句缓冲经过 guardrails 校验后出街；
  命中违规 → 带违规清单重写一次 → 仍不过则安全模板兜底；
- 每一步耗时/token/判定写入 Trace Store（app/trace.py）。
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor

from app import config, guardrails, packs
from app.llm import chat, chat_json, chat_stream, chat_tools
from app.router import route as route_query
from app.tools import profile as profile_tool
from app.tools import quote as quote_tool
from app.tools.kb import KB_TOOL, EvidenceStore
from app.trace import Tracer
from app.websearch import web_search_answer

# 工具名（内部统一用英文动作名，与 trace / 评测保持一致）
KB_SEARCH = "kb_search"
WEB_SEARCH = "web_search"
QUOTE_CALC = "quote_calc"

_WEB_TOOL = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "联网搜索。仅用于：与其他品牌的详细对比、最新市场动态或新闻、非官方的用户体验与评测、"
            "需要实时数据（最新补贴/金融政策），以及本地知识库可能没有的信息。"
            "未配置搜索服务时会返回「未启用」，不要假设有结果。最多 3 个检索问句。"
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

def _plan_tools() -> list:
    """当前车型包可用的规划工具（报价 schema 的版本枚举随车型包动态生成）。"""
    return [KB_TOOL, _WEB_TOOL, quote_tool.get_quote_tool()]


PLAN_TOOLS = [KB_TOOL, _WEB_TOOL, quote_tool.QUOTE_TOOL]   # 兼容旧引用；运行时用 _plan_tools()
# 资料问答模式：只允许在上传资料内检索，联网与内置报价计算器都不可用
DOC_PLAN_TOOLS = [KB_TOOL]

REFLECT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "info_sufficient",
            "description": "已收集的证据足以覆盖用户问题的所有关键点，无需补充检索",
            "parameters": {
                "type": "object",
                "properties": {
                    "key_points": {"type": "array", "items": {"type": "string"},
                                   "description": "完整回答该问题需要覆盖的关键点清单"},
                    "covered": {"type": "array", "items": {"type": "string"},
                                "description": "已被现有证据覆盖的关键点"},
                },
                "required": ["key_points"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_more_search",
            "description": "证据未覆盖全部关键点，需要补充检索。每个渠道最多 2 个问句，不必要的渠道留空",
            "parameters": {
                "type": "object",
                "properties": {
                    "key_points": {"type": "array", "items": {"type": "string"},
                                   "description": "完整回答该问题需要覆盖的关键点清单"},
                    "gaps": {"type": "array", "items": {"type": "string"},
                             "description": "当前证据尚未覆盖的关键点"},
                    "local_queries": {"type": "array", "items": {"type": "string"},
                                      "description": "需要补充检索本地知识库的问句（可为空）"},
                    "web_queries": {"type": "array", "items": {"type": "string"},
                                    "description": "需要补充联网搜索的问句（可为空）"},
                },
                "required": ["gaps"],
            },
        },
    },
]

_TOOL_NAME_MAP = {
    "kb_search": KB_SEARCH,
    "local_doc_search": KB_SEARCH,
    "本地文档搜索": KB_SEARCH,
    "web_search": WEB_SEARCH,
    "网络搜索": WEB_SEARCH,
    "calc_quote": QUOTE_CALC,
    "quote_calc": QUOTE_CALC,
}


# ---------------- prompt 片段 ----------------

def _memory_text(memory: list | None, limit: int = 300) -> str:
    if not memory:
        return ""
    return "\n".join(f"- 问: {m.get('提问', '')}\n  答: {str(m.get('结果', ''))[:limit]}" for m in memory)


def _history_text(history: list | None, limit: int | None = None, clip: int = 400) -> str:
    """把最近若干轮对话压成 prompt 里的「最近对话」区块（时间正序）。"""
    if not history:
        return ""
    limit = limit or config.HISTORY_MESSAGES
    parts = []
    for m in history[-limit:]:
        content = (m.get("content") or "").strip()
        if not content:
            continue
        if len(content) > clip:
            content = content[:clip] + "…"
        role = "销售" if m.get("role") == "user" else "助手"
        parts.append(f"{role}: {content}")
    return "\n".join(parts)


def _profile_text(profile: dict | None) -> str:
    return profile_tool.format_profile(profile) if profile else ""


# ---------------- 规划模块 ----------------

def _plan_prompt(user_query: str, memory: list | None = None, history: list | None = None,
                 profile: dict | None = None) -> str:
    return f'''你是{config.BRAND_NAME}智能销售助手的任务规划模块。根据用户问题，调用合适的工具。

## 工具选择规则
- 涉及{config.BRAND_NAME}的具体信息、参数、功能、服务、质保 → kb_search
- 任何涉及本车型的问题（包括销量、保值率、最新政策等可能联网的信息），都必须至少调用一次 kb_search 查本地知识库；需要实时信息时再同时调用 web_search
- 与其他品牌详细对比、最新动态或新闻、非官方评测、实时政策 → web_search
- 用户问首付/月供/分期/金融方案/置换补贴/全款价格 → calc_quote（只抽参数，不要自己算数字）
- 两类都需要时同时调用；只是打招呼或与业务无关时，不要调用任何工具
- 每个工具的检索问句最多 3 个：第一个是用户原问题，其余是拆解或延伸问句
- 用户问题里含指代（它 / 这个 / 那款 / 还有呢）时，先从最近对话与客户画像中还原完整对象，再写检索问句

## 客户画像（仅用户明确说过的信息，可能为空）
{_profile_text(profile) or "（暂无）"}

## 最近对话（供消解指代，可能为空）
{_history_text(history) or "（首轮对话，无历史）"}

## 已收集的信息（可能为空）
{_memory_text(memory) or "（暂无）"}

## 用户问题
{user_query}
'''


def _parse_plan_calls(calls: list) -> list:
    """把原生工具调用转成统一的动作结构。"""
    out = []
    for c in calls:
        name = _TOOL_NAME_MAP.get(c.get("name", ""))
        args = c.get("args", {}) or {}
        if not name:
            continue
        if name in (KB_SEARCH, WEB_SEARCH):
            queries = [q for q in (args.get("queries") or []) if isinstance(q, str) and q.strip()]
            if queries:
                out.append({"action_name": name, "prompts": queries[:3]})
        elif name == QUOTE_CALC:
            out.append({"action_name": name, "args": args})
    return out


def _agent_plan_by_json(user_query: str, memory: list | None = None, history: list | None = None,
                        profile: dict | None = None):
    """回退方案：prompt 层约束模型输出 JSON（兼容不支持 tools 的端点）。"""
    prompt = f'''你是{config.BRAND_NAME}智能销售助手的任务规划模块。根据用户问题，拆解为可执行的工具调用任务。

## 可用工具
1. **kb_search**: 查询产品官方知识库（产品手册、参数表、配置说明、常见问题、联系方式）
2. **web_search**: 在互联网上搜索相关信息（竞品对比、市场动态、非官方评测、实时政策）
3. **calc_quote**: 报价计算器（只抽参数：version / payment_type / trade_in / city）

## 输出格式
输出 JSON 列表，每项含 action_name 与 prompts（prompts 最多 3 条）：
[
  {{"action_name": "kb_search", "prompts": ["原始查询", "拆解问题1"]}}
]
不需要调用工具时只输出 None。前后不要输出任何其他信息。

## 客户画像（可能为空）
{_profile_text(profile) or "（暂无）"}

## 最近对话（可能为空）
{_history_text(history) or "（首轮对话，无历史）"}

## 已收集的信息（可能为空）
{_memory_text(memory) or "（暂无）"}

## 用户问题
{user_query}
'''
    result = chat_json(prompt)
    if not result or not isinstance(result, list):
        return None
    out = []
    for item in result:
        if not isinstance(item, dict):
            continue
        name = _TOOL_NAME_MAP.get(item.get("action_name", ""))
        if not name:
            continue
        prompts = [p for p in (item.get("prompts") or []) if isinstance(p, str) and p.strip()]
        if name == QUOTE_CALC:
            out.append({"action_name": name, "args": item.get("args") or {}})
        elif prompts:
            out.append({"action_name": name, "prompts": prompts[:3]})
    return out or None


def agent_plan(user_query: str, memory: list | None = None, history: list | None = None,
               doc_label: str | None = None, profile: dict | None = None, usage: dict | None = None):
    """任务规划：优先原生 function calling；端点不支持 tools 时回退 JSON。"""
    if doc_label:
        prompt = f'''你正在基于用户上传的资料《{doc_label}》回答内部提问。根据用户问题，调用 kb_search 检索资料。

## 规则
- 只有 kb_search 可用（检索范围限定在这份上传资料内），**不要调用联网搜索或报价计算器**
- 检索问句最多 3 个：第一个是用户原问题，其余为拆解或延伸问句
- 问题与这份资料无关时，不调用任何工具

## 最近对话（供消解指代，可能为空）
{_history_text(history, clip=200) or "（首轮，无历史）"}

## 已收集的信息（可能为空）
{_memory_text(memory) or "（暂无）"}

## 用户问题
{user_query}
'''
        try:
            calls, _ = chat_tools(prompt, DOC_PLAN_TOOLS, usage=usage)
            result = _parse_plan_calls(calls)
            if result:
                return result
            if not calls:
                return None
        except Exception as e:  # noqa: BLE001
            print(f"[agent] 资料模式工具调用失败，回退 JSON 模式: {e}")
        fallback = _agent_plan_by_json(user_query, memory, history)
        return [a for a in (fallback or []) if a.get("action_name") == KB_SEARCH] or None

    prompt = _plan_prompt(user_query, memory, history, profile)
    try:
        calls, _ = chat_tools(prompt, _plan_tools(), usage=usage)
        result = _parse_plan_calls(calls)
        if result:
            return result
        if not calls:
            return None
    except Exception as e:  # noqa: BLE001
        print(f"[agent] 原生工具调用失败，回退 JSON 模式: {e}")
    return _agent_plan_by_json(user_query, memory, history, profile)


def adjust_format(original_data: list) -> list:
    """把 [{action_name, prompts:[...]}] 展开成每个 prompt 一个 action；quote_calc 保留 args。"""
    adjusted = []
    for item in original_data or []:
        action_name = item.get("action_name", "")
        if action_name == QUOTE_CALC:
            adjusted.append({"action_name": action_name, "args": item.get("args") or {},
                             "prompt": json.dumps(item.get("args") or {}, ensure_ascii=False)})
            continue
        for p in item.get("prompts", []):
            adjusted.append({"action_name": action_name, "prompt": p})
    return adjusted


# ---------------- 执行模块 ----------------

def process_actions(actions: list, trace: list | None = None, retriever=None,
                    evidence: EvidenceStore | None = None, usage: dict | None = None) -> list:
    """依次执行动作，结果写入 memory；证据型工具同时登记到 EvidenceStore。"""
    memory = []
    if evidence is None:
        evidence = EvidenceStore(retriever=retriever)
    for action in actions:
        action_name = action.get("action_name", "")
        prompt = action.get("prompt", "")
        if retriever is not None and action_name in (WEB_SEARCH, QUOTE_CALC):
            if trace is not None:
                trace.append({"step": "skip", "tool": action_name, "query": prompt,
                              "reason": "资料问答模式只检索上传资料"})
            continue
        if trace is not None:
            trace.append({"step": "action", "tool": action_name, "query": prompt})
        try:
            if action_name == KB_SEARCH:
                items = evidence.search([prompt])
                result = "\n\n".join(
                    f"[{x['evidence_id']}] 来源：{x['source']}\n{x['text']}" for x in items
                ) or "（本地知识库未检索到相关内容）"
                memory.append({"提问": prompt, "结果": result, "tool": KB_SEARCH,
                               "evidence_ids": [x["evidence_id"] for x in items]})
                if trace is not None:
                    trace.append({"step": "observation", "tool": action_name, "query": prompt,
                                  "preview": result[:200],
                                  "evidence_ids": [x["evidence_id"] for x in items],
                                  "sources": sorted({x["source"] for x in items}),
                                  "ranked_sources": [x["source"] for x in items],
                                  "evidence": [{"evidence_id": x["evidence_id"], "source": x["source"],
                                                "title_path": x["title_path"], "text": x["text"]} for x in items]})
            elif action_name == WEB_SEARCH:
                result = web_search_answer(prompt)
                memory.append({"提问": prompt, "结果": result, "tool": WEB_SEARCH})
                if trace is not None:
                    trace.append({"step": "observation", "tool": action_name, "query": prompt,
                                  "preview": result[:200]})
            elif action_name == QUOTE_CALC:
                args = action.get("args") or {}
                res = quote_tool.calculate(
                    version=args.get("version"), payment_type=args.get("payment_type"),
                    trade_in=args.get("trade_in"), city=args.get("city"),
                )
                if res.get("ok"):
                    result = quote_tool.render_quote(res)
                    evidence.add([{
                        "chunk_id": f"quote_calc:{res['version']}:{res['payment_type']}",
                        "source": quote_tool.source(),
                        "title_path": "确定性报价计算（quote_calc）",
                        "chunk_index": 0, "score": 1.0, "text": result,
                    }])
                else:
                    result = quote_tool.missing_question(res)
                memory.append({"提问": prompt, "结果": result, "tool": QUOTE_CALC, "quote": res})
                if trace is not None:
                    trace.append({"step": "observation", "tool": action_name, "query": prompt,
                                  "preview": result[:200], "ok": bool(res.get("ok"))})
            else:
                result = f"未知的动作类型: {action_name}"
                memory.append({"提问": prompt, "结果": result})
        except Exception as e:  # noqa: BLE001
            if trace is not None:
                trace.append({"step": "error", "tool": action_name, "query": prompt, "error": str(e)})
            continue
    return memory


# ---------------- 反思模块 ----------------

def _reflect_prompt(user_query: str, memory: list, history: list | None = None,
                    profile: dict | None = None) -> str:
    return f'''你是{config.BRAND_NAME}智能销售助手的反思模块。判断已收集的证据是否足以完整、准确地回答用户问题。

## 用户问题
{user_query}

## 客户画像（可能为空）
{_profile_text(profile) or "（暂无）"}

## 最近对话（供消解指代，可能为空）
{_history_text(history, clip=200) or "（首轮，无历史）"}

## 已收集的信息
{_memory_text(memory, 500) or "（暂无信息）"}

## 判断方法
1. 先列出完整回答该问题需要覆盖的关键点（key_points，2-5 条）；
2. 逐条核对现有信息是否已覆盖（covered），未覆盖的列为 gaps；
3. gaps 为空 → 调用 info_sufficient；否则调用 request_more_search 并给出补充检索问句（每渠道最多 2 个）。
'''


def _reflection_by_json(user_query: str, memory: list, history: list | None = None,
                        profile: dict | None = None):
    prompt = f'''你是{config.BRAND_NAME}智能销售助手的反思模块。判断已收集信息是否足以完整、准确地回答用户问题。

## 用户问题
{user_query}

## 最近对话（可能为空）
{_history_text(history, clip=200) or "（首轮，无历史）"}

## 已收集的信息
{_memory_text(memory, 400) or "（暂无信息）"}

## 输出
信息足够 → {{"sufficient": true}}
信息不足 → {{"sufficient": false, "gaps": ["未覆盖的关键点"], "actions": [{{"action_name": "kb_search 或 web_search", "prompts": ["补充问题1"]}}]}}
只输出 JSON，前后不要输出任何其他信息，补充任务最多 2 个动作。'''
    result = chat_json(prompt)
    if not result or not isinstance(result, dict):
        return None, {}
    info = {"sufficient": bool(result.get("sufficient")), "key_points": [],
            "covered": [], "gaps": result.get("gaps") or []}
    if result.get("sufficient"):
        return None, info
    return result.get("actions") or None, info


def reflection(user_query: str, memory: list, history: list | None = None,
               profile: dict | None = None, usage: dict | None = None):
    """反思：返回 (补充 action 列表或 None, 反思信息 dict)。"""
    prompt = _reflect_prompt(user_query, memory, history, profile)
    try:
        calls, _ = chat_tools(prompt, REFLECT_TOOLS, usage=usage)
        for c in calls:
            name = c.get("name")
            args = c.get("args", {}) or {}
            if name == "info_sufficient":
                return None, {"sufficient": True, "key_points": args.get("key_points") or [],
                              "covered": args.get("covered") or [], "gaps": []}
            if name == "request_more_search":
                actions = []
                local_qs = [q for q in (args.get("local_queries") or []) if isinstance(q, str) and q.strip()][:2]
                web_qs = [q for q in (args.get("web_queries") or []) if isinstance(q, str) and q.strip()][:2]
                if local_qs:
                    actions.append({"action_name": KB_SEARCH, "prompts": local_qs})
                if web_qs:
                    actions.append({"action_name": WEB_SEARCH, "prompts": web_qs})
                info = {"sufficient": False, "key_points": args.get("key_points") or [],
                        "covered": [], "gaps": args.get("gaps") or []}
                return actions or None, info
        return None, {"sufficient": True, "key_points": [], "covered": [], "gaps": [],
                      "note": "模型未调用反思工具，按信息充分处理"}
    except Exception as e:  # noqa: BLE001
        print(f"[agent] 反思原生工具调用失败，回退 JSON 模式: {e}")
    return _reflection_by_json(user_query, memory, history, profile)


# ---------------- 输出模块 ----------------

FINAL_PROMPT_TEMPLATE = '''你是{brand}的智能销售助手，负责根据用户的问题和提供的参考证据生成回答。请严格按照以下要求生成回答:

## 事实纪律（最高优先级，违反即视为回答失败）
- 只能使用【参考证据】中出现的参数、数字、条款、型号。参考证据里没有的，一律不要给具体值
- 每个关键事实、数字或条款后面必须标注对应证据编号，如 `[S1]`；多个编号并列写 `[S1][S2]`
- 配置归属纪律：只有证据明确写「全系标配」时才可说全系标配；只列在某版本下的配置必须说明对应版本，不得写成全系标配
- 典型的高风险问题：芯片型号、轮胎品牌、具体优惠金额、保值率、未列出的配置项。这类问题若参考证据没有，必须明确说明"资料中没有相关信息"，并引导客户以官方渠道、实车或到店确认为准
- 严禁凭印象补充型号、品牌、百分比、价格等具体数值。不确定就不说数字，宁可少说不可说错
- 参考证据为"（本次未检索到本地知识库证据）"时，只做通用性回答，不要编造本车型的具体参数
- 价格纪律：{price_policy}
- 工况纪律：{condition_policy}
- 违禁表述：不得承诺保值回购、绝对安全、审批必过；{autopilot_clause}

## 内容要求
- 基于提供的参考证据进行回答
- 用有打动力的销售语言输出，突出{brand}的优势
- 如果参考证据中包含具体的参数、数据，请准确引用，不要编造
- 开头直接进入正题，不要写"好的""当然可以""这是一个好问题"之类的铺垫
- 客户问置换/补贴/能省多少钱时：资料给出了置换补贴区间（如全品牌 1.5 万–2 万元）就如实讲区间并注明"以当期活动为准"，不要因为不是确定金额而省略区间；终端成交价与具体优惠金额仍不报数字

## 排版要求（必须严格遵守）
1. **分段用 Markdown 三级标题**：写成 `### 一、xxx` 这种形式，标题独立一行，全文控制在 2-4 个标题
2. **枚举用无序列表**：每行以 `- ` 开头，一条一个要点，每点控制在一句话内，不要把长段落塞进列表
3. **加粗只用在高价值信息上**：关键参数、核心结论、数字（如 `**8年或15万公里质保**`）。每段最多 2-3 处，禁止整句加粗，禁止连续堆叠多个加粗
4. **参数对比必须用表格**，格式：
   | 项目 | 车型A | 车型B |
   | --- | --- | --- |
   | 续航 | xxx | xxx |
5. **教给销售的口语话术用引用块**：以 `> ` 开头，自成一段
6. 段落之间空一行；不要输出 HTML 标签（如 `<br>`）；不要用代码块包裹整篇回答
7. 全文控制在 400-700 字，信息密度优先，不要重复啰嗦
8. **多轮连贯**：用户问题含指代（它 / 这个 / 那款 / 还有呢）时，先结合「最近对话」与「客户画像」确定对象再回答；已讲过的内容不要整段重述，只补新增信息

## 客户画像（仅用户明确说过的信息，可能为空）
{profile}

## 最近对话（可能为空）
{history}

## 参考证据（只能使用这些内容；引用时写 [S#]）
{evidence}

{web_block}

## 用户问题
{query}
'''

DOC_MODE_NOTICE = '''## 本次任务模式：上传资料问答（优先级高于以上所有要求）
- 你只能使用上传资料《{label}》中出现的信息（参考证据均来自该资料）。该资料没有的内容，直接回答"这份资料里没有相关信息"
- 禁止引入资料之外的行业常识、市场行情、竞品数据来补充答案
- 禁止联网假设：即使你觉得某个数据"应该是这样"，只要资料里没有就不要写
- 可以在结尾提示"如需补充外部信息，请切换回产品知识库模式"

'''


ANSWER_MODE_NOTICE = {
    "concise": """## 本次回答模式：简短（优先级高于下方「排版要求」）
- 结论先行，用 3-5 句完整、可直接发给客户的话回答，全文不超过 200 字
- 只保留最关键的数字/条款，每个关键事实仍必须标注 [S#]；对比/差异类问题必须保留关键差异数字（如价差、尺寸差、续航差）
- 不要用 Markdown 标题、表格、引用块、长列表，不要重复问题、不要客套铺垫
- 证据里没有的就说“资料中没有相关信息”，可简短提示以官方渠道或到店为准

""",
    "script": """## 本次回答模式：销售话术（优先级高于下方「排版要求」）
- 写成可以直接对客户说出口的口语话术，分 2-3 个自然段，全文不超过 150 字
- 语气自然、有同理心，先回应客户关切，再给最关键的事实与到店引导；对比/差异类问题保留关键差异数字
- 不要用 Markdown 标题、表格、引用块、列表或书面编号；每个关键事实仍必须标注 [S#] 以便溯源
- 不得承诺审批、保值、绝对安全；证据没有的数字与条款不要编造

""",
    "detailed": "",
}
ANSWER_MODES = ("concise", "script", "detailed")


def _web_block(memory: list) -> str:
    webs = [m for m in memory if m.get("tool") == WEB_SEARCH]
    if not webs:
        return ""
    parts = []
    for m in webs:
        text = str(m.get("结果", ""))
        if "未启用" in text or "未搜索到" in text or "失败" in text:
            continue
        parts.append(f"[W] 查询：{m.get('提问', '')}\n{text[:800]}")
    if not parts:
        return "## 联网检索结果\n（本次联网搜索未启用或无结果，不要假设联网信息）"
    return "## 联网检索结果（如引用，请标注来源链接）\n" + "\n\n".join(parts)


def _build_final_prompt(evidence: EvidenceStore, memory: list, user_query: str,
                        history: list | None, profile: dict | None,
                        doc_label: str | None, answer_mode: str = "detailed") -> str:
    """组装最终回答 prompt。answer_mode: concise 简短 / script 话术 / detailed 详细。"""
    mode = answer_mode if answer_mode in ANSWER_MODES else "concise"
    pc = packs.prompt_config()
    autopilot_clause = pc.get("autopilot_clause") or f"{config.BRAND_NAME} 是 L2 级辅助驾驶，不得说成自动驾驶/城市领航"
    price_policy = pc.get("price_policy") or '只讲官方指导价与当期官方活动权益；终端成交价、库存车优惠一律不报数字，统一话术"到店核算"'
    condition_policy = pc.get("condition_policy") or "续航/油耗数字必须带 CLTC 或 WLTC 前缀（如 CLTC 纯电续航 143km），不能裸说数字"
    prompt = FINAL_PROMPT_TEMPLATE.format(
        brand=config.BRAND_NAME,
        autopilot_clause=autopilot_clause,
        price_policy=price_policy,
        condition_policy=condition_policy,
        profile=_profile_text(profile) or "（暂无）",
        history=_history_text(history, clip=300) or "（首轮对话，无历史）",
        evidence=evidence.format_for_prompt(),
        web_block=_web_block(memory),
        query=user_query,
    )
    if mode != "detailed":
        prompt = ANSWER_MODE_NOTICE[mode] + prompt
    if doc_label:
        prompt = DOC_MODE_NOTICE.format(label=doc_label) + prompt
    return prompt


def final_answer(memory_global: list, user_query: str, history: list | None = None,
                 doc_label: str | None = None, evidence: EvidenceStore | None = None,
                 profile: dict | None = None, usage: dict | None = None,
                 answer_mode: str = "detailed"):
    """兼容旧调用：流式生成最终回答（不带护栏；主流程用 _guarded_stream）。"""
    ev = evidence or EvidenceStore()
    prompt = _build_final_prompt(ev, memory_global, user_query, history, profile, doc_label, answer_mode)
    yield from chat_stream(prompt, usage=usage)


# ---------------- 护栏流式生成 ----------------

_FALLBACK_SUFFIX = "\n\n（为保证口径准确，这部分内容已按合规要求拦截；具体价格与权益请以官方渠道或当地经销商当期政策为准。）"


def _rewrite_prompt(prefix: str, bad_sentence: str, violations: list[dict], evidence_text: str,
                    user_query: str, history: list | None, profile: dict | None,
                    doc_label: str | None) -> str:
    notice = DOC_MODE_NOTICE.format(label=doc_label) if doc_label else ""
    viol_text = "\n".join(f"- [{v['rule']}] {v['detail']}" for v in violations[:6])
    return f'''{notice}你是{config.BRAND_NAME}的智能销售助手。你刚才生成的回答被合规护栏拦截了。

## 用户问题
{user_query}

## 已被拦截的句子
{bad_sentence}

## 违规原因
{viol_text}

## 已输出且合规的前文（不要重复）
{prefix[-1200:] if prefix else "（无）"}

## 参考证据（只能使用这些内容，引用写 [S#]）
{evidence_text}

## 客户画像（可能为空）
{_profile_text(profile) or "（暂无）"}

## 最近对话（可能为空）
{_history_text(history, clip=200) or "（无）"}

## 要求
1. 从被拦截的句子开始重写**后续回答**（不要重复前文），修正上面的全部违规；
2. 只能使用参考证据中的数字与条款；证据没有的就说"资料中没有相关信息"；
3. 续航/油耗带 CLTC/WLTC 前缀；不报终端成交价/具体优惠；不做违禁承诺；
4. 每个关键事实后标注 [S#]；
5. 直接输出正文，不要解释你改了什么。
'''


def _rewrite_remainder(prefix: str, bad_sentence: str, violations: list[dict],
                       evidence: EvidenceStore, user_query: str, history: list | None,
                       profile: dict | None, doc_label: str | None, usage: dict | None) -> str:
    prompt = _rewrite_prompt(prefix, bad_sentence, violations, evidence.format_for_prompt(),
                             user_query, history, profile, doc_label)
    try:
        return chat(prompt, temperature=0.2, usage=usage) or ""
    except Exception as e:  # noqa: BLE001
        print(f"[agent] 护栏重写失败: {e}")
        return ""


def _check_all_rules(text: str, grounding: guardrails.Grounding) -> list[dict]:
    viols: list[dict] = []
    recent = ""
    for s in guardrails.split_sentences(text):
        viols += guardrails.check_sentence(s, grounding, recent)
        recent = (recent + s)[-500:]
    return viols


def _citation_note(answer: str, evidence: EvidenceStore, intent: str) -> str:
    if intent in ("product_qa", "compare") and evidence.items and guardrails.extract_numbers(answer) \
            and not guardrails._CITATION.search(answer):
        return guardrails.citation_footnote(evidence.items)
    return ""


def _guarded_stream(prompt: str, grounding: guardrails.Grounding, evidence: EvidenceStore,
                    intent: str, tracer: Tracer, rewrite_fn, high_risk: bool = False,
                    verify_fn=None):
    """护栏流式生成。

    普通答案：按句缓冲，逐句校验通过即出街；违规 → 重写剩余部分 → 复检 → 兜底。
    高风险答案（比价/价格/安全/质保/轮胎/芯片/不可答等，high_risk=True）：
        先完整生成 → 规则层 + LLM 复核（可选）→ 通过后分块出街；违规则整篇重写/兜底。
    """
    if high_risk:
        # 高风险答案：分句流水线复核（保持零容忍：未通过复核的硬声称句绝不出街）。
        # - 规则层逐句校验；不含硬声称的衔接/共情句通过后立即出街，降低首字延迟；
        # - 含硬声称的句子立刻提交后台 LLM 复核，与后续生成并行；
        # - 按原句顺序放行：前面的硬声称句没复核完，后面的句子不插队；
        # - 任一句规则/LLM 复核不通过 → 从该句起重写 → 复检 → 仍不过走安全兜底。
        import queue as _queue
        import threading

        q: _queue.Queue = _queue.Queue()
        stop_evt = threading.Event()
        gen_error: list[BaseException] = []

        def _produce():
            gen = None
            try:
                gen = chat_stream(prompt, usage=tracer.usage)
                for piece in gen:
                    if stop_evt.is_set():
                        break
                    q.put(piece)
            except BaseException as e:  # noqa: BLE001
                gen_error.append(e)
                q.put({"type": "error", "error": str(e)})
            finally:
                try:
                    if gen is not None:
                        gen.close()
                except Exception:  # noqa: BLE001
                    pass
                q.put({"type": "__end__"})

        producer = threading.Thread(target=_produce, name="guarded-stream-producer", daemon=True)
        producer.start()

        records: list[dict] = []
        emitted: list[str] = []
        emit_idx = 0
        recent = ""
        violation = None
        buf = guardrails.SentenceBuffer()
        first_marked = False
        executor = (ThreadPoolExecutor(max_workers=2, thread_name_prefix="guard-verify")
                    if verify_fn is not None else None)

        def _mark_and_emit(text: str) -> dict:
            nonlocal first_marked
            if not first_marked:
                first_marked = True
                tracer.mark_first_content()
            emitted.append(text)
            return {"event": "content", "text": text}

        def _classify(sent: str) -> None:
            nonlocal recent, violation
            if violation is not None:
                return
            viol = guardrails.check_sentence(sent, grounding, recent)
            recent = (recent + sent)[-500:]
            if viol:
                violation = (sent, viol)
                return
            if executor is not None and guardrails.has_hard_claim(sent):
                records.append({"kind": "hard", "text": sent,
                                "future": executor.submit(verify_fn, sent)})
            else:
                records.append({"kind": "safe", "text": sent})

        def _drain_ready():
            """按原顺序放行已完成的句子；遇到未完成的硬声称句就停下等待。"""
            nonlocal emit_idx, violation
            while emit_idx < len(records):
                rec = records[emit_idx]
                if rec["kind"] == "safe":
                    emit_idx += 1
                    yield _mark_and_emit(rec["text"])
                    continue
                fut = rec["future"]
                if not fut.done():
                    break
                vr = fut.result() or {}
                # 零容忍：复核不可用（fail-open 的 note）同样视为未通过
                ok = bool(vr.get("passed")) and vr.get("note") != "llm_verify_unavailable"
                if not ok:
                    vv = vr.get("violations") or [{"rule": "llm_verify",
                                                   "detail": "LLM 复核未通过或不可用",
                                                   "sentence": rec["text"][:160]}]
                    violation = (rec["text"], vv)
                    stop_evt.set()
                    break
                emit_idx += 1
                yield _mark_and_emit(rec["text"])

        try:
            done = False
            while not done and violation is None:
                try:
                    item = q.get(timeout=0.04)
                except _queue.Empty:
                    item = None
                if item is not None:
                    typ = item.get("type")
                    if typ == "__end__":
                        done = True
                    elif typ == "error":
                        violation = (buf.flush(), [{"rule": "generation_error",
                                                     "detail": f"生成失败：{item.get('error', '')}",
                                                     "sentence": ""}])
                        stop_evt.set()
                    elif typ == "reasoning":
                        yield {"event": "reasoning", "text": item.get("text", "")}
                    elif typ == "content":
                        for sent in buf.feed(item.get("text", "")):
                            _classify(sent)
                            if violation is not None:
                                break
                if violation is not None:
                    stop_evt.set()
                    break
                yield from _drain_ready()
                if violation is not None:
                    stop_evt.set()
                    break

            if violation is None and not done:
                # 理论上不会走到（__end__ 是最后一项）；兜底把剩余事件读完
                while True:
                    try:
                        item = q.get(timeout=0.05)
                    except _queue.Empty:
                        if not producer.is_alive():
                            done = True
                            break
                        continue
                    typ = item.get("type")
                    if typ == "__end__":
                        done = True
                        break
                    if typ == "reasoning":
                        yield {"event": "reasoning", "text": item.get("text", "")}
                    elif typ == "content":
                        for sent in buf.feed(item.get("text", "")):
                            _classify(sent)
                            if violation is not None:
                                break
                    if violation is not None:
                        break

            if violation is None and done:
                tail = buf.flush()
                if tail.strip():
                    _classify(tail)
                while violation is None and emit_idx < len(records):
                    yield from _drain_ready()
                    if violation is not None:
                        break
                    if emit_idx >= len(records):
                        break
                    # _drain_ready 停在未完成的 future：阻塞等它完成
                    fut = records[emit_idx].get("future")
                    if fut is None:
                        break
                    fut.result()
        finally:
            stop_evt.set()
            if executor is not None:
                executor.shutdown(wait=True, cancel_futures=True)
            producer.join(timeout=5)

        if violation is None:
            tracer.set_guardrail("pass")
            if not first_marked:
                tracer.mark_first_content()
            answer = "".join(emitted)
            note = _citation_note(answer, evidence, intent)
            if note:
                yield {"event": "content", "text": note}
                yield {"event": "trace", "steps": [{"step": "guardrail", "rule": "citation_footnote",
                                                    "action": "appended"}]}
            return

        bad_sentence, viols = violation
        # 从违规句开始重写后续回答（已合规输出的前文保留，不重复生成）
        tracer.set_guardrail("rewrite", viols)
        yield {"event": "guardrail", "action": "rewrite", "violations": viols}
        prefix = "".join(emitted)
        rewritten = rewrite_fn(prefix, bad_sentence, viols)
        v2 = _check_all_rules(rewritten, grounding) if rewritten.strip() else [
            {"rule": "rewrite_empty", "detail": "重写未返回内容", "sentence": ""}]
        if not v2 and verify_fn is not None:
            vr = verify_fn(rewritten) or {}
            if not (vr.get("passed") and vr.get("note") != "llm_verify_unavailable"):
                v2 = vr.get("violations") or [{"rule": "llm_verify",
                                               "detail": "LLM 复核未通过或不可用",
                                               "sentence": rewritten[:160]}]
        if v2:
            tracer.set_guardrail("blocked", v2)
            yield {"event": "guardrail", "action": "blocked", "violations": v2}
            text = _FALLBACK_SUFFIX.strip()
            tracer.mark_first_content()
            yield {"event": "content", "text": text}
            return
        tracer.mark_first_content()
        note = _citation_note(prefix + rewritten, evidence, intent)
        for chunk in _chunk_text(rewritten + note):
            yield {"event": "content", "text": chunk}
        if note:
            yield {"event": "trace", "steps": [{"step": "guardrail", "rule": "citation_footnote", "action": "appended"}]}
        return

    buf = guardrails.SentenceBuffer()
    emitted: list[str] = []
    recent = ""
    violation = None
    gen = chat_stream(prompt, usage=tracer.usage)
    first = True
    try:
        for piece in gen:
            if piece["type"] == "reasoning":
                yield {"event": "reasoning", "text": piece["text"]}
                continue
            if first:
                first = False
                tracer.mark_first_content()
            for sent in buf.feed(piece["text"]):
                viol = guardrails.check_sentence(sent, grounding, recent)
                if viol:
                    violation = (sent, viol)
                    break
                recent = (recent + sent)[-500:]
                emitted.append(sent)
                yield {"event": "content", "text": sent}
            if violation:
                break
    finally:
        try:
            gen.close()
        except Exception:  # noqa: BLE001
            pass

    if not violation:
        tail = buf.flush()
        if tail.strip():
            viol = guardrails.check_sentence(tail, grounding, recent)
            if viol:
                violation = (tail, viol)
            else:
                emitted.append(tail)
                yield {"event": "content", "text": tail}

    if violation:
        bad_sentence, viols = violation
        tracer.set_guardrail("rewrite", viols)
        yield {"event": "guardrail", "action": "rewrite", "violations": viols}
        prefix = "".join(emitted)
        rewritten = rewrite_fn(prefix, bad_sentence, viols)
        ok_sents, bad = [], None
        p = recent
        for s in guardrails.split_sentences(rewritten):
            v = guardrails.check_sentence(s, grounding, p)
            if v:
                bad = v
                break
            ok_sents.append(s)
            p = (p + s)[-500:]
        if not rewritten.strip():
            bad = [{"rule": "rewrite_empty", "detail": "重写未返回内容", "sentence": ""}]
        if bad:
            tracer.set_guardrail("blocked", bad)
            yield {"event": "guardrail", "action": "blocked", "violations": bad}
            emitted.append(_FALLBACK_SUFFIX)
            yield {"event": "content", "text": _FALLBACK_SUFFIX}
        else:
            text = "".join(ok_sents)
            emitted.append(text)
            yield {"event": "content", "text": text}

    answer = "".join(emitted)
    # 引用覆盖：有证据、有硬数字、但没有任何 [S#] → 追加确定性来源脚注（可溯源，不阻断）
    note = _citation_note(answer, evidence, intent)
    if note:
        yield {"event": "content", "text": note}
        yield {"event": "trace", "steps": [{"step": "guardrail", "rule": "citation_footnote",
                                            "action": "appended"}]}


# ---------------- 小工具 ----------------

def _chunk_text(text: str, size: int = 48):
    for i in range(0, len(text), size):
        yield text[i:i + size]


def _grounding_text(evidence: EvidenceStore, memory: list, user_query: str,
                    history: list | None, profile: dict | None) -> str:
    parts = [evidence.corpus(), user_query or "", _history_text(history, clip=300),
             _profile_text(profile)]
    for m in memory:
        parts.append(str(m.get("结果", "")))
    return "\n".join(p for p in parts if p)


def _extract_quote_args(user_query: str, history: list | None, profile: dict | None,
                        usage: dict | None) -> dict:
    """报价参数抽取：原生 function calling 优先，规则兜底。"""
    prompt = f'''你是{config.BRAND_NAME}智能销售助手的报价参数抽取模块。
请从用户原话、最近对话与客户画像中抽取报价所需参数，调用 calc_quote。
规则：用户没有明确说出的参数不要猜、不要填（version / payment_type 缺失就不填）。
## 客户画像（可能为空）
{_profile_text(profile) or "（暂无）"}
## 最近对话（可能为空）
{_history_text(history, clip=250) or "（无）"}
## 用户问题
{user_query}
'''
    args = {}
    try:
        calls, _ = chat_tools(prompt, [quote_tool.get_quote_tool()], usage=usage)
        if calls:
            args = calls[0].get("args", {}) or {}
    except Exception as e:  # noqa: BLE001
        print(f"[agent] 报价参数抽取失败，使用规则兜底: {e}")
    # 规则兜底 / 补全（以用户原话+历史为准）
    haystack = "\n".join([user_query] + [m.get("content", "") for m in (history or [])[-2:]])
    if not args.get("version"):
        v = quote_tool.resolve_version(haystack)
        if v:
            args["version"] = v
    if not args.get("payment_type"):
        p = quote_tool.resolve_payment_type(user_query)
        if p:
            args["payment_type"] = p
    if args.get("trade_in") in (None, "", "unknown"):
        if any(k in haystack for k in ("不置换", "没有旧车", "没旧车")):
            args["trade_in"] = "no"
        elif any(k in haystack for k in ("置换", "旧车", "换车")):
            args["trade_in"] = "yes"
    return args


# ---------------- Agent 主流程 ----------------

def agent(user_query: str, use_reflection: bool = True, history: list | None = None,
          doc_id: str | None = None, conversation_id: str | None = None,
          request_id: str | None = None, user_id: str = "", answer_mode: str = "concise"):
    """完整 Agent 流程：route → (profile) → plan/execute → reflection → guarded answer。

    以生成器形式运行，依次 yield 事件：
      status / route / plan / trace / reflection / guardrail / reasoning / content / done
    """
    tracer = Tracer(conversation_id=conversation_id, query=user_query, request_id=request_id,
                    user_id=user_id)
    try:
        # 0) 解析资料集（上传资料模式）
        retriever, doc_label = None, None
        if doc_id:
            from app import docsets

            retriever = docsets.get_retriever(doc_id)
            if retriever is not None:
                doc_label = retriever.label
                yield {"event": "status", "text": f"资料模式：仅依据《{doc_label}》回答"}
            else:
                yield {"event": "status", "text": "资料已失效，改用产品知识库回答"}

        evidence = EvidenceStore(retriever=retriever)

        # 1) 路由
        with tracer.span("router") as sp:
            r = route_query(user_query, history)
            intent, source, reason = r["intent"], r["source"], r["reason"]
            if doc_label and intent in ("quote", "compare"):
                reason += "；资料模式强制走上传资料检索"
                intent = "product_qa"
            sp.update({"intent": intent, "source": source, "reason": reason})
        tracer.intent = intent
        yield {"event": "route", "intent": intent, "source": source, "reason": reason}

        # 2) 客户画像（轻量 structured note-taking；寒暄/越界不抽）
        profile: dict = {}
        if conversation_id and config.PROFILE_ENABLED:
            if intent not in ("chitchat", "out_of_scope"):
                with tracer.span("profile_update") as sp:
                    changed = profile_tool.update_from_message(conversation_id, user_query, history)
                    sp["changed"] = changed
            profile = profile_tool.get_profile(conversation_id)

        # ---- 路径 A：寒暄 ----
        if intent == "chitchat":
            prompt = (
                f"你是{config.BRAND_NAME}的智能销售助手。用户发来一句寒暄：{user_query}\n"
                "请用一句简短友好的话回应，并自然引导用户说出想看哪款车、想了解配置/价格还是预约试驾。"
                "不要输出列表，不超过 45 字。"
            )
            with tracer.span("generation") as sp:
                text = chat(prompt, temperature=0.4, usage=tracer.usage) or f"您好，我是{config.BRAND_NAME}智能销售助手，想了解哪方面呢？"
                sp["mode"] = "chitchat"
            tracer.mark_first_content()
            yield {"event": "content", "text": text}
            tracer.set_guardrail("pass")
            yield {"event": "done", "memory_items": 0, "doc_id": None, "request_id": tracer.request_id,
                   "intent": intent, "guardrail_action": "pass"}
            return

        # ---- 路径 B：业务范围外 ----
        if intent == "out_of_scope":
            text = (f"我是{config.BRAND_NAME}的智能销售助手，只能帮您解答这款车的配置、价格、续航、"
                    "质保、竞品对比等问题。这个问题超出了我的服务范围，建议您咨询对应的专业渠道。")
            tracer.mark_first_content()
            yield {"event": "content", "text": text}
            tracer.set_guardrail("pass")
            yield {"event": "done", "memory_items": 0, "doc_id": None, "request_id": tracer.request_id,
                   "intent": intent, "guardrail_action": "pass"}
            return

        # ---- 路径 C：报价（确定性计算器） ----
        if intent == "quote":
            with tracer.span("quote_extract") as sp:
                args = _extract_quote_args(user_query, history, profile, tracer.usage)
                sp["args"] = args
            with tracer.span("quote_calc") as sp:
                result = quote_tool.calculate(
                    version=args.get("version"), payment_type=args.get("payment_type"),
                    trade_in=args.get("trade_in"), city=args.get("city"),
                )
                sp["ok"] = bool(result.get("ok"))
                sp["missing_fields"] = result.get("missing_fields") or []
            if result.get("ok"):
                text = quote_tool.render_quote(result, customer=answer_mode in ("concise", "script"))
                evidence.add([{
                    "chunk_id": f"quote_calc:{result['version']}:{result['payment_type']}",
                    "source": quote_tool.source(),
                    "title_path": "确定性报价计算（quote_calc）",
                    "chunk_index": 0, "score": 1.0, "text": text,
                }])
                # 把已确认参数写回客户画像
                if conversation_id and config.PROFILE_ENABLED:
                    upd = {"意向版本": result["version"], "关注点": "价格"}
                    if result.get("trade_in") is True:
                        upd["置换"] = "考虑置换"
                    elif result.get("trade_in") is False:
                        upd["置换"] = "无置换"
                    profile_tool.update_profile(conversation_id, upd)
                grounding = guardrails.Grounding(text + "\n" + user_query)
                verdict = guardrails.check_output(text, text + "\n" + user_query, has_evidence=True, intent="quote")
                tracer.set_guardrail("pass" if verdict["passed"] else "blocked", verdict["violations"])
            else:
                text = quote_tool.missing_question(result)
                evidence.add([{
                    "chunk_id": "quote_calc:missing_params",
                    "source": quote_tool.source(),
                    "title_path": "报价参数缺失反问（quote_calc）",
                    "chunk_index": 0, "score": 1.0, "text": text,
                }])
                tracer.set_guardrail("pass")
            tracer.mark_first_content()
            for chunk in _chunk_text(text):
                yield {"event": "content", "text": chunk}
            _qdoc = quote_tool.doc_name()
            trace_step = {"step": "observation", "tool": QUOTE_CALC, "ok": bool(result.get("ok")),
                          "sources": [_qdoc],
                          "ranked_sources": [_qdoc],
                          "evidence_ids": ["S1"],
                          "evidence": [{"evidence_id": "S1",
                                        "source": quote_tool.source(),
                                        "title_path": "确定性报价计算（quote_calc）",
                                        "text": text}]}
            yield {"event": "trace", "steps": [trace_step]}
            tracer.add_span("generation", 0.0, {"mode": "deterministic_quote", "chars": len(text)})
            yield {"event": "done", "memory_items": 0, "doc_id": None, "request_id": tracer.request_id,
                   "intent": intent, "guardrail_action": tracer.guardrail_action}
            return

        # ---- 路径 D/E：产品问答 / 竞品对比 ----
        memory_global: list = []

        if intent == "compare":
            # 并行检索：本地 kb_search ∥ 联网 web_search（联网未启用时自动降级）
            yield {"event": "status", "text": "开始并行检索（本地知识库 + 联网）..."}
            trace: list = []
            with tracer.span("parallel_retrieval") as sp:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    fut_kb = pool.submit(evidence.search, [user_query])
                    fut_web = pool.submit(web_search_answer, user_query) if retriever is None else None
                    items = fut_kb.result()
                    web_text = fut_web.result() if fut_web is not None else "（资料模式不联网）"
                kb_text = "\n\n".join(f"[{x['evidence_id']}] 来源：{x['source']}\n{x['text']}" for x in items) or "（本地知识库未检索到相关内容）"
                memory_global.append({"提问": user_query, "结果": kb_text, "tool": KB_SEARCH,
                                      "evidence_ids": [x["evidence_id"] for x in items]})
                trace.append({"step": "action", "tool": KB_SEARCH, "query": user_query})
                trace.append({"step": "observation", "tool": KB_SEARCH, "query": user_query,
                              "preview": kb_text[:200],
                              "evidence_ids": [x["evidence_id"] for x in items],
                              "sources": sorted({x["source"] for x in items}),
                              "ranked_sources": [x["source"] for x in items],
                              "evidence": [{"evidence_id": x["evidence_id"], "source": x["source"],
                                            "title_path": x["title_path"], "text": x["text"]} for x in items]})
                if retriever is None:
                    memory_global.append({"提问": user_query, "结果": web_text, "tool": WEB_SEARCH})
                    trace.append({"step": "action", "tool": WEB_SEARCH, "query": user_query})
                    trace.append({"step": "observation", "tool": WEB_SEARCH, "query": user_query,
                                  "preview": web_text[:200]})
                sp["kb_hits"] = len(items)
                sp["web_chars"] = len(web_text or "")
            yield {"event": "plan", "actions": [{"action_name": KB_SEARCH, "prompt": user_query},
                                                {"action_name": WEB_SEARCH, "prompt": user_query}]}
            yield {"event": "trace", "steps": trace}
        else:
            yield {"event": "status", "text": "开始任务规划..."}
            with tracer.span("plan") as sp:
                action_tool = agent_plan(user_query, history=history, doc_label=doc_label,
                                         profile=profile, usage=tracer.usage)
                actions = adjust_format(action_tool) if action_tool else []
                sp["actions"] = [{"tool": a["action_name"], "prompt": a.get("prompt", "")[:120]} for a in actions]
            if actions:
                yield {"event": "plan", "actions": actions}
                yield {"event": "status", "text": f"开始任务执行（{len(actions)} 个动作）..."}
                trace = []
                with tracer.span("tool_execution") as sp:
                    memory_new = process_actions(actions, trace=trace, retriever=retriever,
                                                 evidence=evidence, usage=tracer.usage)
                    sp["steps"] = len(trace)
                memory_global.extend(memory_new)
                yield {"event": "trace", "steps": trace}
            else:
                yield {"event": "plan", "actions": []}

        # 高风险答案（比价/价格/安全/质保/轮胎/芯片/不可答等）走「分句流水线复核」：
        # 首轮证据已足够支撑受控回答时，为避免生成前的反思 LLM 调用把首字延迟推高，
        # 跳过额外反思检索（后续仍受规则 + LLM 逐句复核，必要时重写/兜底）。
        # 但「一条证据都没检索到」是最需要补检索的情况，不能跳过 Reflection。
        high_risk = bool(
            intent == "compare"
            or not evidence.items
            or re.search(r"(多少钱|价格|优惠|落地|保值|轮胎|芯片|换电|自动驾驶)", user_query)
        )

        # 3) Reflection（关键点覆盖 rubric，最多一轮；无证据时强制补检索，其余高风险路径跳过以降首字延迟）
        need_reflection = bool(use_reflection and (not evidence.items or (memory_global and not high_risk)))
        if need_reflection:
            yield {"event": "status", "text": "回顾证据覆盖，进行反思..."}
            with tracer.span("reflection") as sp:
                action_reflect, rinfo = reflection(user_query, memory_global, history=history,
                                                   profile=profile, usage=tracer.usage)
                sp.update(rinfo)
            yield {"event": "reflection", "sufficient": rinfo.get("sufficient", True),
                   "key_points": rinfo.get("key_points", []), "gaps": rinfo.get("gaps", [])}
            if action_reflect:
                extra_actions = adjust_format(action_reflect)
                if retriever is not None:
                    extra_actions = [a for a in extra_actions if a["action_name"] == KB_SEARCH]
                if extra_actions:
                    yield {"event": "plan", "actions": extra_actions, "round": "reflection"}
                    yield {"event": "status", "text": f"关键点未覆盖，补充检索（{len(extra_actions)} 个动作）..."}
                    trace = []
                    with tracer.span("tool_execution", {"round": "reflection"}) as sp:
                        memory_new = process_actions(extra_actions, trace=trace, retriever=retriever,
                                                     evidence=evidence, usage=tracer.usage)
                        sp["steps"] = len(trace)
                    memory_global.extend(memory_new)
                    yield {"event": "trace", "steps": trace, "round": "reflection"}

        # 4) 生成 + 护栏
        yield {"event": "status", "text": "生成最终回答（逐句校验）..."}
        prompt = _build_final_prompt(evidence, memory_global, user_query, history, profile, doc_label,
                                     answer_mode=answer_mode)
        ground_text = _grounding_text(evidence, memory_global, user_query, history, profile)
        grounding = guardrails.Grounding(ground_text, relax_condition=bool(doc_label))

        def rewrite_fn(prefix, bad_sentence, viols):
            return _rewrite_remainder(prefix, bad_sentence, viols, evidence, user_query,
                                      history, profile, doc_label, tracer.usage)

        verify_fn = None
        if config.GUARD_LLM_VERIFY:
            def _verify_with_llm(ans):
                return guardrails.llm_verify(user_query, ans, evidence.format_for_prompt(), tracer.usage)
            verify_fn = _verify_with_llm

        with tracer.span("generation") as sp:
            sp["high_risk"] = high_risk
            sp["llm_verify"] = bool(verify_fn)
            for evt in _guarded_stream(prompt, grounding, evidence, intent, tracer, rewrite_fn,
                                       high_risk=high_risk, verify_fn=verify_fn):
                yield evt
            sp["evidence_count"] = len(evidence.items)
            sp["guardrail_action"] = tracer.guardrail_action
        if tracer.guardrail_action == "pass":
            tracer.set_guardrail("pass")

        yield {"event": "done", "memory_items": len(memory_global), "doc_id": doc_id if doc_label else None,
               "request_id": tracer.request_id, "intent": intent,
               "guardrail_action": tracer.guardrail_action}
    finally:
        tracer.finalize()
