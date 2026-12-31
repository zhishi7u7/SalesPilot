"""确定性报价计算器（LLM 只抽参数，数字不进生成区间）。

报价数据（版本/指导价/座位布局/付款方案/置换区间/口径文案/来源）全部来自当前车型包
packs/<id>/pack.json 的 quote 配置；默认 es9 与历史版本完全兼容。
口径纪律：
- 只讲官方指导价与当期官方活动权益；终端成交价 / 库存车优惠一律不报数字，引导到店核算；
- 置换补贴只给区间，不替客户算成确定金额；
- 0 首付低利率方案资料未给出利率与期数 → 不给月供数字，明确说明以当期金融政策为准；
- 缺失版本或付款方式时不猜，返回 missing_fields 让 Agent 反问。
"""
from __future__ import annotations

from app import packs

PAYMENT_TYPES = ["全款", "5成首付2年0息", "0首付低利率"]
TRADE_IN_RANGE_WAN = (1.5, 2.0)
VERSIONS: dict[str, dict] = {}


def _q() -> dict:
    return packs.quote_config()


def versions() -> dict[str, dict]:
    return _q().get("versions") or {}


def payment_types() -> list[str]:
    return _q().get("payment_types") or PAYMENT_TYPES


def trade_in_range() -> tuple[float, float]:
    r = _q().get("trade_in_range_wan") or list(TRADE_IN_RANGE_WAN)
    return (float(r[0]), float(r[1]))


def source() -> str:
    return _q().get("source") or "knowledge/03-版本配置与价格.md"


def doc_name() -> str:
    return _q().get("doc_name") or "03-版本配置与价格.md"


def get_quote_tool() -> dict:
    """按当前车型包生成 calc_quote 的工具 schema（版本枚举随车型包变化）。"""
    vs = versions()
    pts = payment_types()
    return {
        "type": "function",
        "function": {
            "name": "calc_quote",
            "description": (
                "确定性报价计算器：根据车型版本与付款方式计算官方指导价、首付、月供。"
                "只用于价格/首付/月供/分期/金融方案/置换补贴相关的问题。"
                "必须从用户原话或最近对话中抽取参数；用户没有明确说出的参数不要猜、不要填。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "version": {
                        "type": "string",
                        "enum": list(vs.keys()),
                        "description": "车型版本。用户只说了简称时按上下文对应到具体版本；不确定就不填",
                    },
                    "payment_type": {
                        "type": "string",
                        "enum": pts,
                        "description": "付款方式：" + " / ".join(pts) + "。用户没说就不填",
                    },
                    "trade_in": {
                        "type": "string",
                        "enum": ["yes", "no", "unknown"],
                        "description": "是否涉及旧车置换；用户没说填 unknown",
                    },
                    "city": {"type": "string", "description": "用户提到的城市（可选）"},
                },
                "required": [],
            },
        },
    }


# 兼容旧引用：默认车型包的 schema（运行时调用方应使用 get_quote_tool()）
QUOTE_TOOL = get_quote_tool()
VERSIONS = versions()


def _resolve_es9(t: str, vs: dict[str, dict]) -> str | None:
    """ES9 口语/简称归一（保持历史行为完全一致）。"""
    is_traveler = "旅行者" in t or "六座" in t or "6座" in t
    is_pro = "pro" in t
    is_max = "max" in t
    if not is_pro and not is_max:
        if "顶配" in t or "最高配" in t:
            is_max = True
        elif "入门" in t or "最低配" in t or "丐版" in t:
            is_pro = True
    if is_traveler and is_pro and not is_max:
        return "旅行者 2.0T 143km Pro"
    if is_traveler and is_max:
        return "旅行者 2.0T 143km Max"
    if not is_traveler and is_pro and not is_max:
        return "2.0T 143km Pro"
    if not is_traveler and is_max:
        return "2.0T 143km Max"
    for name in vs:
        if name.lower().replace(" ", "") in t:
            return name
    return None


def resolve_version(text: str | None) -> str | None:
    """把用户口语/简称归一到当前车型包的标准版本名；无法确定返回 None。"""
    if not text:
        return None
    vs = versions()
    t = str(text).strip().lower().replace(" ", "")
    for name in vs:
        if name.lower().replace(" ", "") == t:
            return name
    if packs.current_id() == "es9":
        return _resolve_es9(t, vs)
    # 通用：先完整版本名包含，再按配置别名（长别名优先，避免 Pro 抢先匹配 Max Pro 之类）
    for name in sorted(vs, key=len, reverse=True):
        if name.lower().replace(" ", "") in t:
            return name
    aliases = _q().get("version_aliases") or {}
    for alias in sorted(aliases, key=len, reverse=True):
        if alias.lower().replace(" ", "") in t:
            target = aliases[alias]
            if target in vs:
                return target
    return None


def resolve_payment_type(text: str | None) -> str | None:
    if not text:
        return None
    pts = payment_types()
    t = str(text).strip().lower().replace(" ", "")
    if t in [p.lower().replace(" ", "") for p in pts]:
        for p in pts:
            if p.lower().replace(" ", "") == t:
                return p
    if any(k in t for k in ("全款", "一次付清", "一次性")):
        return "全款"
    if any(k in t for k in ("0首付", "零首付", "低利率", "零首付")):
        return "0首付低利率"
    if any(k in t for k in ("5成", "五成", "0息", "零息", "免息", "0月供", "0利息", "两年", "2年")):
        return "5成首付2年0息"
    return None


def resolve_trade_in(value) -> bool | None:
    if isinstance(value, bool):
        return value
    t = str(value or "").strip().lower()
    if t in ("yes", "y", "true", "1", "是", "有", "置换"):
        return True
    if t in ("no", "n", "false", "0", "否", "没有", "无", "不置换"):
        return False
    return None


def _fmt_wan(v: float) -> str:
    return f"{v:.2f} 万元"


def calculate(version: str | None = None, payment_type: str | None = None,
              trade_in=None, city: str | None = None) -> dict:
    """确定性计算（数据来自当前车型包）。"""
    q = _q()
    vs = q.get("versions") or {}
    pts = q.get("payment_types") or PAYMENT_TYPES
    v = resolve_version(version)
    p = resolve_payment_type(payment_type)
    t = resolve_trade_in(trade_in)

    missing = []
    if not v:
        missing.append("version")
    if not p:
        missing.append("payment_type")
    if missing:
        return {
            "ok": False,
            "missing_fields": missing,
            "valid_versions": [{"name": k, **val} for k, val in vs.items()],
            "valid_payment_types": pts,
            "message": "参数不足，需要先向用户确认：" + "、".join(missing),
        }

    spec = vs[v]
    price = spec["price_wan"]
    lines: list[dict] = []
    notes: list[str] = []
    computable_monthly = True
    guide_item = q.get("guide_item", "官方指导价")
    half = q.get("half_down") or {}
    zero = q.get("zero_down") or {}

    lines.append({"item": guide_item, "value": _fmt_wan(price), "tier": "官方指导价档"})

    if p == "全款":
        lines.append({"item": "付款方式", "value": "全款", "tier": "—"})
        lines.append({"item": half.get("total_item", "车价合计（按指导价）"), "value": _fmt_wan(price), "tier": "官方指导价档"})
        if q.get("full_payment_note"):
            notes.append(q["full_payment_note"])
    elif p == "5成首付2年0息":
        ratio = float(half.get("down_ratio", 0.5))
        months = int(half.get("months", 24))
        down = round(price * ratio, 2)
        loan = round(price - down, 2)
        monthly_yuan = round(loan * 10000 / months, 2)
        lines.append({"item": "付款方式", "value": half.get("payment_display", half.get("label", "5 成首付 · 2 年 0 月供 0 利息")), "tier": "—"})
        lines.append({"item": half.get("down_item", f"首付（{int(ratio * 100)}%）"), "value": _fmt_wan(down), "tier": "活动权益档"})
        lines.append({"item": half.get("loan_item", "贷款本金"), "value": _fmt_wan(loan), "tier": "—"})
        lines.append({"item": half.get("monthly_item", f"月供（{months} 期）"), "value": f"{monthly_yuan:,.2f} 元", "tier": "活动权益档"})
        lines.append({"item": half.get("interest_item", "总利息"), "value": half.get("interest_value", "0 元"), "tier": "活动权益档"})
        if half.get("note"):
            notes.append(half["note"])
    else:  # 0首付低利率
        computable_monthly = False
        lines.append({"item": "付款方式", "value": zero.get("label", "0 首付低利率方案"), "tier": "—"})
        lines.append({"item": "首付", "value": zero.get("down_value", "0 元"), "tier": "活动权益档"})
        notes.extend(zero.get("notes") or ["资料未提供 0 首付低利率方案的具体利率与期数，不给出月供数字；具体利率、期数与月供以当期金融政策及到店核算为准。"])

    if t is True:
        trade_in_text = q.get("trade_in_yes", "")
        trade_tier = "活动权益档"
    elif t is False:
        trade_in_text = q.get("trade_in_no", "不涉及旧车置换")
        trade_tier = "—"
    else:
        trade_in_text = q.get("trade_in_unknown", "")
        trade_tier = "活动权益档"
    lines.append({"item": "置换补贴", "value": trade_in_text, "tier": trade_tier})

    notes.extend(q.get("general_notes") or [])
    if city:
        notes.append((q.get("city_note") or "城市：{city}；具体权益按您所在城市当期政策核算。").format(city=city))

    return {
        "ok": True,
        "pack": packs.current_id(),
        "version": v,
        "seats": spec.get("seats"),
        "layout": spec.get("layout", ""),
        "style": spec.get("style", ""),
        "price_wan": price,
        "payment_type": p,
        "trade_in": t,
        "city": city or "",
        "computable_monthly": computable_monthly,
        "lines": lines,
        "notes": notes,
        "source": source(),
    }


def render_quote(result: dict, customer: bool = False) -> str:
    """把计算结果渲染成确定性 Markdown（不经过 LLM 生成）。

    customer=True（简短/话术模式）：去掉内部「口径」列与内部合规备注，改成可直接发客户的清单；
    customer=False（详细模式/旧调用）：保留完整口径表，与历史行为一致。
    """
    if not result.get("ok"):
        return ""
    demo = packs.is_demo()
    title = f"{result['version']}（{result['seats']} 座 · {result['layout']}）"
    if customer:
        lines = "\n".join(f"- {x['item']}：{x['value']}" for x in result["lines"])
        # 只保留对客户有意义的说明（全款/分期方案说明、0 首付未提供利率期数说明）
        keep_notes = []
        for n in result["notes"]:
            if any(k in n for k in ("官方活动", "合成演示活动", "以当期", "落地费用", "未提供", "未给出")):
                keep_notes.append(n)
        if demo:
            keep_notes.append("以上为合成演示数据，非官方口径，仅用于演示。")
        keep_notes.append("具体成交价与当期权益以当地经销商核算为准，到店给您一张落地价清单。")
        # 去重保序
        seen, uniq = set(), []
        for n in keep_notes:
            if n not in seen:
                seen.add(n)
                uniq.append(n)
        notes = "\n".join(f"- {n}" for n in uniq)
        return (
            f"### 报价测算：{title}\n\n"
            f"{lines}\n\n"
            f"{notes}\n"
        )
    rows = "\n".join(
        f"| {x['item']} | {x['value']} | {x['tier']} |" for x in result["lines"]
    )
    notes = "\n".join(f"- {n}" for n in result["notes"])
    return (
        f"### 报价测算：{title}\n\n"
        "| 项目 | 金额 / 说明 | 口径 |\n"
        "| --- | --- | --- |\n"
        f"{rows}\n\n"
        f"{notes}\n"
    )


def missing_question(result: dict) -> str:
    """缺参反问的确定性模板（不编造、不替用户做选择）。"""
    missing = result.get("missing_fields") or []
    lines = ["为了给您算得准确，还需要确认："]
    if "version" in missing:
        opts = "；".join(
            f"{v['name']}（{v['seats']} 座，{v['price_wan']:.2f} 万元）"
            for v in result.get("valid_versions", [])
        )
        lines.append(f"1. **意向版本**：{opts}")
    if "payment_type" in missing:
        opts = " / ".join(result.get("valid_payment_types", []))
        lines.append(f"2. **付款方式**：{opts}")
    lines.append("\n您告诉我这两项（以及是否有旧车置换），我再给您逐项列清楚。")
    return "\n".join(lines)
