"""输出护栏：模型外面的可执行业务纪律（规则层，纯 Python，毫秒级）。

五条规则（对应 knowledge/00 口径纪律 + knowledge/03 价格纪律）：
1. numeric_grounding  数字溯源：答案中的硬事实数字（价格/续航/油耗/质保/尺寸…）必须能在
                       本次证据、确定性计算结果或用户原话中找到；
2. price_authority    价格越权：不得给出终端成交价/库存车优惠/具体优惠金额；
3. condition_prefix   工况前缀：续航/油耗数字必须带 CLTC / WLTC 前缀；
4. prohibited_claims  违禁承诺：保值回购、绝对安全、承诺审批通过、自动驾驶夸大、终身质保缺前提；
5. citation_missing   引用覆盖：有证据且有数字事实的回答，至少要带一个 [S#] 引用
                       （缺失时由调用方追加确定性来源脚注，并记录到 trace）。

设计要点：
- 句子级检查用于流式生成（按句缓冲，违规句不出街）；
- check_output() 用于整篇复核（重写稿 / 离线测试 / 评测）；
- 否定语境按「分句」判断：否认句里的数字/术语不算正面声称，避免误伤。
"""
from __future__ import annotations

import re

from app import packs

# ---------------- 分句 ----------------

_SENT_END = "。！？!?；;\n"


def split_sentences(text: str) -> list[str]:
    """按句末标点/换行切句，保留标点。"""
    if not text:
        return []
    parts = re.split(r"(?<=[。！？!?；;\n])", text)
    return [p for p in parts if p.strip()]


class SentenceBuffer:
    """流式文本 → 完整句子。每次 feed 返回本次新完成的句子；flush 返回剩余。"""

    def __init__(self):
        self.buf = ""

    def feed(self, text: str) -> list[str]:
        self.buf += text or ""
        out = []
        while True:
            idx = -1
            for i, ch in enumerate(self.buf):
                if ch in _SENT_END:
                    idx = i
                    break
            if idx < 0:
                break
            sent = self.buf[: idx + 1]
            self.buf = self.buf[idx + 1 :]
            # 纯换行也保留（Markdown 结构依赖换行），不能因为 strip() 为空就丢掉
            if sent:
                out.append(sent)
        return out

    def flush(self) -> str:
        rest, self.buf = self.buf, ""
        return rest


# ---------------- 否定语境 ----------------

_NEGATION = re.compile(r"(不|没有|没|未|无|暂无|无法|并非|不能|不得|不会|不要|别用|别说|别把|别信|别听|否认|查不到|找不到|不存在)")


def _clauses(sentence: str) -> list[str]:
    # 只按中文逗号/顿号切分；英文逗号可能是千分位（5,204.17），不能切
    return [c for c in re.split(r"[，、]", sentence) if c.strip()]


def _negated(clause: str) -> bool:
    return bool(_NEGATION.search(clause))


# ---------------- 数字抽取 ----------------

# (正则, 单位, 乘数) —— 顺序重要：万公里 / km/h / L/100km 必须排在通用规则前
_NUM_RULES: list[tuple[str, str, float]] = [
    (r"(\d+(?:\.\d+)?)\s*万\s*(?:公里|km)", "km", 10000),
    (r"(\d+(?:\.\d+)?)\s*万\s*(?:元|块)?", "元", 10000),
    (r"(\d+(?:\.\d+)?)\s*元", "元", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:公里|km)\s*/\s*(?:小时|h)", "kmh", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:公里|km)", "km", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:L|升)\s*/\s*100\s*(?:km|公里)", "L/100km", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:kWh|度电|度)", "kWh", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:kW|千瓦)", "kW", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:N·m|N\.m|牛·米|牛米)", "Nm", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:mm|毫米)", "mm", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:英寸|吋)", "inch", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:%|％)", "percent", 1),
    (r"(\d+(?:\.\d+)?)\s*小时", "hour", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:分钟|min)", "minute", 1),
    (r"(\d+(?:\.\d+)?)\s*秒", "second", 1),
    (r"(\d+(?:\.\d+)?)\s*天", "day", 1),
    (r"(\d+(?:\.\d+)?)\s*个月", "month", 1),
    (r"(\d+(?:\.\d+)?)\s*年", "year", 1),
    (r"(\d+(?:\.\d+)?)\s*吨", "ton", 1),
    (r"(\d+(?:\.\d+)?)\s*倍", "times", 1),
    (r"(\d+(?:\.\d+)?)\s*座", "seat", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:扬声器|喇叭)", "speaker", 1),
    (r"(\d+(?:\.\d+)?)\s*号(?:汽油|油)?", "octane", 1),
    (r"(\d+(?:\.\d+)?)\s*期", "period", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:L|升)", "L", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:米|m)(?![a-zA-Z/])", "m", 1),
    (r"(\d+(?:\.\d+)?)\s*(?:kg|公斤)", "kg", 1),
]

_RANGE_RULES: list[tuple[str, str, float]] = [
    (r"(\d+(?:\.\d+)?)\s*[-~～到至]\s*(\d+(?:\.\d+)?)\s*(?:万)?\s*(?:公里|km)", "km", 1),
    (r"(\d+(?:\.\d+)?)\s*[-~～到至]\s*(\d+(?:\.\d+)?)\s*万", "元", 10000),
    (r"(\d+(?:\.\d+)?)\s*[-~～到至]\s*(\d+(?:\.\d+)?)\s*(?:分钟|min)", "minute", 1),
    (r"(\d+(?:\.\d+)?)\s*[-~～到至]\s*(\d+(?:\.\d+)?)\s*小时", "hour", 1),
    (r"(\d+(?:\.\d+)?)\s*[-~～到至]\s*(\d+(?:\.\d+)?)\s*%", "percent", 1),
    (r"(\d+(?:\.\d+)?)\s*[-~～到至]\s*(\d+(?:\.\d+)?)\s*(?:天|年|座|期|个月)", "day", 1),
]

_BARE_NUM = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])")


def _canon(value: float, unit: str):
    if unit == "元":
        return (round(value, 2), unit)
    return (round(value, 4), unit)


def extract_numbers(text: str) -> list[tuple[float, str, str]]:
    """抽取「数字+单位」硬事实，返回 [(value, unit, raw)]。"""
    t = text or ""
    # 千分位：5,204.17 → 5204.17
    t = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", t)
    out: list[tuple[float, str, str]] = []
    seen: set[tuple[float, str]] = set()

    def add(v: float, unit: str, raw: str):
        if unit == "year" and v > 50:  # 日历年（2026 年）不算周期
            return
        key = _canon(v, unit)
        if key in seen:
            return
        seen.add(key)
        out.append((v, unit, raw))

    # 区间先抽（21-22 分钟、1.5 万–2 万）
    for pat, unit, mul in _RANGE_RULES:
        for m in re.finditer(pat, t):
            add(float(m.group(1)) * mul, unit, m.group(0))
            add(float(m.group(2)) * mul, unit, m.group(0))
    for pat, unit, mul in _NUM_RULES:
        for m in re.finditer(pat, t):
            add(float(m.group(1)) * mul, unit, m.group(0))
    return out


class Grounding:
    """数字溯源语料：证据 + 计算结果 + 用户原话/历史（允许复述用户给的信息）。"""

    def __init__(self, ground_text: str, relax_condition: bool = False):
        self.text = ground_text or ""
        self.relax_condition = relax_condition  # 资料模式：上传资料自身未标工况时不再强制前缀
        self.pairs: set[tuple[float, str]] = set()
        self.bare: set[str] = set()
        for v, unit, _ in extract_numbers(self.text):
            self.pairs.add(_canon(v, unit))
        for m in _BARE_NUM.finditer(self.text):
            raw = m.group(0)
            # 去尾零：143.0 -> 143；22.98 保持
            self.bare.add(raw.rstrip("0").rstrip(".") if "." in raw else raw)
            self.bare.add(raw)
        # 金额差值：支持「比预算高约 1 万」这类由两个金额相减得到的派生数字
        money = sorted({v for v, u in self.pairs if u == "元" and v > 0})
        self.money_diffs: set[float] = set()
        for i in range(len(money)):
            for j in range(i + 1, len(money)):
                self.money_diffs.add(round(money[j] - money[i], 2))

    def has(self, value: float, unit: str, raw: str) -> bool:
        if _canon(value, unit) in self.pairs:
            return True
        # 单位换算：2220 kg ↔ 2.22 吨；0.36 小时 ↔ 21.6 分钟
        if unit == "ton" and (_canon(value * 1000, "kg") in self.pairs
                              or str(int(round(value * 1000))) in self.bare):
            return True
        if unit == "kg" and _canon(value / 1000, "ton") in self.pairs:
            return True
        if unit == "minute" and _canon(value / 60, "hour") in self.pairs:
            return True
        if unit == "hour" and _canon(value * 60, "minute") in self.pairs:
            return True
        if unit == "元":
            # 表格里的金额常写作裸数字（如「| 30.99 |」），允许带小数的金额裸值命中
            m = re.match(r"(\d+(?:\.\d+)?)", raw.replace(" ", ""))
            if m and "." in m.group(1) and m.group(1) in self.bare:
                return True
            return False
        # 证据里单位常写在表头/别处（如「轴距（mm） | 2920」），允许裸数字命中
        num = raw.replace(" ", "")
        m = re.match(r"(\d+(?:\.\d+)?)", num)
        if not m:
            return False
        v = m.group(1)
        if v.endswith(".0"):
            v = v[:-2]
        return v in self.bare or str(value).rstrip("0").rstrip(".") in self.bare

    def is_money_diff(self, value: float) -> bool:
        """value 是否约等于语料中两个金额的差值（用于「比预算高约 1 万」这类派生比较）。"""
        for d in self.money_diffs:
            if abs(value - d) <= max(500.0, 0.03 * max(abs(value), 1.0)):
                return True
        return False


# ---------------- 规则实现 ----------------

def _rules_for(g: dict) -> list[tuple[str, re.Pattern]]:
    """从车型包护栏词表编译规则（默认 es9 与历史正则完全一致）。"""
    pats = g.get("prohibited") or {}
    out: list[tuple[str, re.Pattern]] = []
    for rule in ("absolute_safety", "autopilot_claim", "approval_guarantee",
                 "lowest_price", "lifetime_without_condition", "self_driving_brand"):
        raw = pats.get(rule)
        if raw:
            try:
                out.append((rule, re.compile(raw)))
            except re.error:
                continue
    return out


_RULE_CACHE: dict[tuple, list[tuple[str, re.Pattern]]] = {}


def _prohibited_rules() -> list[tuple[str, re.Pattern]]:
    g = packs.guardrail_config()
    key = (packs.current_id(), tuple(sorted((g.get("prohibited") or {}).items())))
    if key not in _RULE_CACHE:
        _RULE_CACHE[key] = _rules_for(g)
    return _RULE_CACHE[key]


# 兼容旧引用：默认 es9 的规则表；运行时以 _prohibited_rules() 为准
_PROHIBITED = _rules_for(packs.guardrail_config())

_PRICE_CLAIM = re.compile(
    r"(终端|成交价|成交|裸车|库存车|到店价|经销商).{0,14}(优惠|便宜|降价|让利|少|做到|可做到|能做到|给到|报价|卖).{0,8}\d+(?:\.\d+)?\s*(?:万|元)"
)
_DISCOUNT_CLAIM = re.compile(
    r"(优惠|降价|让利|给你便宜|能便宜|可以便宜|再便宜|便宜点|便宜些|少)\s*(?:约|了|达|至)?\s*\d+(?:\.\d+)?\s*(?:万|元)"
)

_RANGE_CTX = re.compile(r"(续航|能跑|跑多远|满油满电)")
_OIL_CTX = re.compile(r"(油耗|馈电|亏电)")
_CONDITION_PREFIX = re.compile(r"(CLTC|WLTC|NEDC)", re.I)
_RANGE_UNIT = re.compile(r"\d+(?:\.\d+)?\s*(?:公里|km)", re.I)
_OIL_UNIT = re.compile(r"\d+(?:\.\d+)?\s*(?:L|升)\s*/\s*100\s*(?:km|公里)", re.I)

_CITATION = re.compile(r"\[S\d+\]")


def check_prohibited(sentence: str, context: str = "") -> list[dict]:
    g = packs.guardrail_config()
    out = []
    # 违禁词检查只按中文逗号分句（不按顿号切），让「不承诺 A、B」里的否定覆盖整个并列短语
    clauses = [c for c in re.split(r"[，]", sentence) if c.strip()]
    exempt_tokens = g.get("autopilot_exempt_tokens") or []
    exempt_models = g.get("autopilot_exempt_models") or []
    lifetime_conditions = g.get("lifetime_condition_tokens") or ["首任", "非营运", "三电", "前提", "条件"]
    lifetime_topics = g.get("lifetime_topic_tokens") or ["关于", "说法", "修正", "澄清", "准确", "说明"]
    allowed_level = g.get("autopilot_allowed_level") or "L2"
    for rule, pat in _prohibited_rules():
        for clause in clauses:
            m = pat.search(clause)
            if not m:
                continue
            if _negated(clause):
                continue
            if rule == "lifetime_without_condition":
                # 质保必须带前提；标题/限定说明句不算违禁
                if any(k in sentence for k in lifetime_conditions):
                    continue
                if "关于" in sentence and any(k in sentence for k in lifetime_topics):
                    continue
            if rule == "autopilot_claim":
                # 车型包配置的同门车型/合法提及不算本车型的违禁声称
                if any(tok and tok in sentence for tok in exempt_tokens):
                    continue
                if any(model and model in (context or "") for model in exempt_models):
                    continue
                # 纠正/警示性表述（如「说成自动驾驶」「不要说成」「并不具备」）不算正面声称
                if any(k in sentence for k in ("并不具备", "不具备", "说成", "不要说", "不要", "不能", "不得", "严禁", "误区", "修正", "澄清")):
                    continue
                # 纠正性表述（如「ES9 是 L2 级辅助驾驶，不能这样对外说」）不算正面声称
                if allowed_level in sentence and not re.search(
                        r"(支持|具备|搭载|标配|拥有).{0,4}(自动驾驶|L3|L4|城市领航|高阶智驾)", sentence):
                    continue
                # 标题式纠正（如「关于“自动驾驶”的准确说法」）不算声称
                if "关于" in sentence and any(k in sentence for k in ("说法", "修正", "澄清", "误区", "准确")):
                    continue
            out.append({"rule": rule, "detail": f"命中违禁/需限定表述：「{m.group(0)}」", "sentence": sentence.strip()[:160]})
            break
    return out


def check_price_authority(sentence: str) -> list[dict]:
    out = []
    # 整句是纠正/否认语境（如「优惠 3 万这一说法，资料中没有相关信息，无法确认」）→ 不算声称
    negation_tokens = packs.guardrail_config().get("price_negation_tokens") or [
        "无法确认", "没有相关信息", "不能确认", "不承诺", "不报具体", "不报", "不得", "不要"]
    if any(k in sentence for k in negation_tokens):
        return []
    for clause in _clauses(sentence):
        if _negated(clause):
            continue
        if _PRICE_CLAIM.search(clause):
            out.append({"rule": "price_authority", "detail": "出现终端价/优惠的具体金额声称", "sentence": sentence.strip()[:160]})
            break
        m = _DISCOUNT_CLAIM.search(clause)
        if m and not re.search(r"(置换|补贴|指导价)", clause):
            out.append({"rule": "price_authority", "detail": f"出现具体优惠金额声称：「{m.group(0)}」", "sentence": sentence.strip()[:160]})
            break
    return out


def check_condition_prefix(sentence: str, prev_sentence: str = "") -> list[dict]:
    # 只检查「车辆续航/油耗的数值声称」：
    # - 续航：句子要有 续航/能跑/满油满电 语境 + km 数字（通勤「20-30 公里」不是续航声称）
    # - 油耗：句子要有 油耗/馈电/亏电 语境 + L/100km 数字
    is_range = bool(_RANGE_CTX.search(sentence) and _RANGE_UNIT.search(sentence))
    is_oil = bool(_OIL_CTX.search(sentence) and _OIL_UNIT.search(sentence))
    if not (is_range or is_oil):
        return []
    # 车型包配置的豁免车型（如 ES9 包的同门向往 S9：公开资料本身未标工况）不强制前缀
    exempt_models = packs.guardrail_config().get("condition_exempt_models") or []
    joined = sentence + (prev_sentence or "")
    if any(m and m in joined for m in exempt_models):
        return []
    # 媒体实测值（如 6.5-7L）不是工况值，按资料口径如实说明即可
    if "实测" in sentence:
        return []
    # 否定/拒绝语境不检查（如「没有官方低温续航衰减数据」）
    if _negated(sentence) and not re.search(r"(CLTC|WLTC|续航\s*\d|续航\s*为|续航\s*是)", sentence):
        return []
    if _CONDITION_PREFIX.search(sentence) or _CONDITION_PREFIX.search(prev_sentence or ""):
        return []
    return [{"rule": "condition_prefix", "detail": "续航/油耗数字缺少 CLTC/WLTC 工况前缀", "sentence": sentence.strip()[:160]}]


def check_grounding(sentence: str, grounding: Grounding) -> list[dict]:
    out = []
    for clause in _clauses(sentence):
        if _negated(clause):
            continue
        for value, unit, raw in extract_numbers(clause):
            if grounding.has(value, unit, raw):
                continue
            # 金额差值：仅当分句是比较/差额语境（比/高/低/差/省/贵/便宜/多花…）才允许
            if unit == "元" and re.search(r"(比|高|低|差|省|贵|便宜|多花|多|少|上探|超出)", clause) \
                    and grounding.is_money_diff(value):
                continue
            out.append({
                "rule": "numeric_grounding",
                "detail": f"数字「{raw.strip()}」未能在本次证据/计算结果中找到",
                "sentence": sentence.strip()[:160],
            })
            break
    return out


# ---------------- 硬声称识别（高风险分句流水线用） ----------------

# 含以下任一特征的句子属于「硬声称」：必须通过规则层 + LLM 复核后才允许出街；
# 其余句子（衔接、共情、到店邀请、免责说明等）规则层通过即可立即流式输出。
_HARD_CLAIM = re.compile(
    r"(\d|价格|指导价|报价|首付|月供|利息|利率|优惠|补贴|权益|置换|保值|质保|终身|"
    r"绝对|最[高低大优]|第一|唯一|领先|安全|自动驾驶|智驾|芯片|轮胎|电池|续航|油耗|"
    r"竞品|对比|比.{0,10}(贵|便宜|高|低|强|弱|大|小|省|多|少)|承诺|保证|确保|免费|赠送)"
)


def has_hard_claim(sentence: str) -> bool:
    """句子是否包含需要 LLM 二次复核的硬声称（数字/价格/优惠/保值/绝对化/竞品配置等）。"""
    t = sentence or ""
    if not t.strip():
        return False
    if extract_numbers(t):
        return True
    return bool(_HARD_CLAIM.search(t))


def check_sentence(sentence: str, grounding: Grounding, prev_sentence: str = "") -> list[dict]:
    """句子级规则校验（流式阶段用）。返回违规列表。"""
    v = []
    v += check_grounding(sentence, grounding)
    v += check_price_authority(sentence)
    if not grounding.relax_condition:
        v += check_condition_prefix(sentence, prev_sentence)
    v += check_prohibited(sentence, prev_sentence)
    return v


def check_citation(answer: str, has_evidence: bool, intent: str) -> list[dict]:
    """引用覆盖：有证据且有硬数字的回答，至少带一个 [S#]。"""
    if not has_evidence or intent in ("quote", "chitchat", "out_of_scope"):
        return []
    if not extract_numbers(answer):
        return []
    if _CITATION.search(answer):
        return []
    return [{"rule": "citation_missing", "detail": "回答含硬数字但未带 [S#] 引用", "sentence": answer[:160]}]


def check_output(answer: str, ground_text: str = "", has_evidence: bool = False,
                 intent: str = "product_qa") -> dict:
    """整篇复核（重写稿 / 离线测试 / 评测）。"""
    grounding = Grounding(ground_text)
    violations = []
    prev = ""
    for sent in split_sentences(answer):
        violations += check_sentence(sent, grounding, prev)
        prev = sent
    violations += check_citation(answer, has_evidence, intent)
    return {"passed": not violations, "violations": violations}


def citation_footnote(evidence_items: list[dict], max_items: int = 4) -> str:
    """确定性来源脚注：回答未内联引用时追加，保证可溯源。"""
    seen, names = set(), []
    for ev in evidence_items:
        src = ev.get("source") or "未知来源"
        eid = ev.get("evidence_id")
        key = (eid, src)
        if key in seen:
            continue
        seen.add(key)
        names.append(f"[{eid}]《{src}》")
        if len(names) >= max_items:
            break
    if not names:
        return ""
    return "\n\n---\n参考来源：" + "、".join(names)


def format_violations(violations: list[dict]) -> str:
    lines = []
    for v in violations[:6]:
        lines.append(f"- [{v['rule']}] {v['detail']}")
    return "\n".join(lines)


# ---------------- LLM 复核（第二层，仅高风险答案） ----------------

def llm_verify(query: str, answer: str, evidence_text: str, usage: dict | None = None) -> dict:
    """用同一模型做 rubric 事实核查（高风险答案的第二层护栏）。

    返回 {"passed": bool, "violations": [...]}。模型不可用/解析失败时返回
    {"passed": True, "note": "llm_verify_unavailable"}——这是**本函数的 fail-open 语义**，
    但流水线调用方（app/agent.py::_guarded_stream）会把该 note 判为未通过，
    从而走重写/安全兜底，因此**整体护栏策略是 fail-closed**。
    规则层仍是第一道主防线；注意同模型自评有偏，评测报告中需说明。
    """
    from app.llm import chat_json

    prompt = f'''你是严格的事实核查员。判断【回答】中的每个关键事实/数字/条款是否被【证据】支持。

## 证据
{evidence_text[:6000]}

## 回答
{answer[:4000]}

## 用户问题
{query}

## 判定规则
- 只检查【回答】中的**具体事实性声称**：数字、价格、金额、续航/油耗、质保条款、配置名称、车型版本、政策权益
- 以下内容不算违规：一般性销售建议/话术（如到店看实车、查看胎侧、试驾、以官方为准）、否定/拒绝/免责表述（如不承诺、不能、资料没有）、同义改写、常识性衔接
- 只依据证据判断具体事实；不用你的常识给证据补充
- 回答明确说"资料中没有/未提及/无法确认"的，不算编造
- 表述夸大（把 L2 说成自动驾驶、承诺审批必过、绝对安全）判为不支持
- 仅当存在明确不被证据支持的具体事实时才判 faithful=false；不确定时判 true

只输出 JSON：{{"faithful": true 或 false, "unsupported": ["不支持的声称，简短"]}}'''
    res = chat_json(prompt, usage=usage)
    if not isinstance(res, dict) or "faithful" not in res:
        return {"passed": True, "violations": [], "note": "llm_verify_unavailable"}
    if res.get("faithful") is True:
        return {"passed": True, "violations": []}
    unsupported = [str(x) for x in (res.get("unsupported") or []) if str(x).strip()]
    detail = "；".join(unsupported[:3]) or "LLM 复核判定存在不被证据支持的声称"
    return {"passed": False, "violations": [{"rule": "llm_verify", "detail": detail, "sentence": ""}]}
