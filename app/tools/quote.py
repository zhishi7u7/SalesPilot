"""确定性报价计算器（LLM 只抽参数，数字不进生成区间）。

数据来源：knowledge/03-版本配置与价格.md（官方指导价 A 级、活动权益 B 级）。
口径纪律：
- 只讲官方指导价与当期官方活动权益；终端成交价 / 库存车优惠一律不报数字，引导到店核算；
- 置换补贴只给区间（1.5–2 万元，以当期活动为准），不替客户算成确定金额；
- 0 首付低利率方案资料未给出利率与期数 → 不给月供数字，明确说明以当期金融政策为准；
- 缺失版本或付款方式时不猜，返回 missing_fields 让 Agent 反问。
"""
from __future__ import annotations

from dataclasses import dataclass, field

# 官方指导价（万元）—— 与 knowledge/03 保持一致
VERSIONS: dict[str, dict] = {
    "2.0T 143km Pro": {"price_wan": 22.98, "seats": 7, "layout": "2+3+2", "style": "龙鳞翼"},
    "2.0T 143km Max": {"price_wan": 24.98, "seats": 7, "layout": "2+3+2", "style": "龙鳞翼"},
    "旅行者 2.0T 143km Pro": {"price_wan": 25.98, "seats": 6, "layout": "2+2+2", "style": "旅行者"},
    "旅行者 2.0T 143km Max": {"price_wan": 26.98, "seats": 6, "layout": "2+2+2", "style": "旅行者"},
}

PAYMENT_TYPES = ["全款", "5成首付2年0息", "0首付低利率"]

TRADE_IN_RANGE_WAN = (1.5, 2.0)

# 工具 schema：给 LLM 抽参用（枚举保证模型只能选合法值；缺参可以不填）
QUOTE_TOOL = {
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
                    "enum": list(VERSIONS.keys()),
                    "description": "车型版本。用户只说了 Pro/Max/旅行者 时按上下文对应到具体版本；不确定就不填",
                },
                "payment_type": {
                    "type": "string",
                    "enum": PAYMENT_TYPES,
                    "description": "付款方式：全款 / 5成首付2年0息 / 0首付低利率。用户没说就不填",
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


def resolve_version(text: str | None) -> str | None:
    """把用户口语/简称归一到标准版本名；无法确定返回 None。"""
    if not text:
        return None
    t = str(text).strip().lower().replace(" ", "")
    if t in VERSIONS:
        return t
    # 标准版 / 龙鳞翼：只提 Pro/Max
    is_traveler = "旅行者" in t or "六座" in t or "6座" in t
    is_pro = "pro" in t
    is_max = "max" in t
    # 纯数字座位/顶配/入门等口语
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
    # 直接包含完整版本名
    for name in VERSIONS:
        if name.lower().replace(" ", "") in t:
            return name
    return None


def resolve_payment_type(text: str | None) -> str | None:
    if not text:
        return None
    t = str(text).strip().lower().replace(" ", "")
    if t in [p.lower().replace(" ", "") for p in PAYMENT_TYPES]:
        for p in PAYMENT_TYPES:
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
    """确定性计算。返回 dict：
    - ok=False 时带 missing_fields（version / payment_type）与反问所需信息；
    - ok=True 时带 lines（每项含口径标签）、notes、computable_monthly 等。
    """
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
            "valid_versions": [{"name": k, **val} for k, val in VERSIONS.items()],
            "valid_payment_types": PAYMENT_TYPES,
            "message": "参数不足，需要先向用户确认：" + "、".join(missing),
        }

    spec = VERSIONS[v]
    price = spec["price_wan"]
    lines: list[dict] = []
    notes: list[str] = []
    computable_monthly = True

    lines.append({"item": "官方指导价", "value": _fmt_wan(price), "tier": "官方指导价档"})

    if p == "全款":
        lines.append({"item": "付款方式", "value": "全款", "tier": "—"})
        lines.append({"item": "车价合计（按指导价）", "value": _fmt_wan(price), "tier": "官方指导价档"})
        notes.append("以上为官方指导价口径；保险、上牌等落地费用以当地实际为准。")
    elif p == "5成首付2年0息":
        down = round(price * 0.5, 2)
        loan = round(price - down, 2)
        monthly_yuan = round(loan * 10000 / 24, 2)
        lines.append({"item": "付款方式", "value": "5 成首付 · 2 年 0 月供 0 利息", "tier": "—"})
        lines.append({"item": "首付（50%）", "value": _fmt_wan(down), "tier": "活动权益档"})
        lines.append({"item": "贷款本金", "value": _fmt_wan(loan), "tier": "—"})
        lines.append({"item": "月供（24 期）", "value": f"{monthly_yuan:,.2f} 元", "tier": "活动权益档"})
        lines.append({"item": "总利息", "value": "0 元", "tier": "活动权益档"})
        notes.append("5 成首付 2 年 0 月供 0 利息为官方活动期方案，以当期金融政策为准；是否可叠加置换补贴以当期活动为准。")
    else:  # 0首付低利率
        computable_monthly = False
        lines.append({"item": "付款方式", "value": "0 首付低利率方案", "tier": "—"})
        lines.append({"item": "首付", "value": "0 元", "tier": "活动权益档"})
        notes.append("资料未提供 0 首付低利率方案的具体利率与期数，不给出月供数字；具体利率、期数与月供以当期金融政策及到店核算为准。")

    if t is True:
        trade_in_text = "全品牌置换补贴 1.5 万–2 万元现金（不同时期/地区不同），以当期活动为准"
        trade_tier = "活动权益档"
    elif t is False:
        trade_in_text = "不涉及旧车置换"
        trade_tier = "—"
    else:
        trade_in_text = "未说明是否置换；如名下有旧车，可确认是否符合置换补贴（官方活动期全品牌 1.5 万–2 万元，以当期为准）"
        trade_tier = "活动权益档"
    lines.append({"item": "置换补贴", "value": trade_in_text, "tier": trade_tier})

    notes.append("终端成交价、库存车优惠一律不报具体数字，统一引导到店核算。")
    if city:
        notes.append(f"城市：{city}；具体权益按您所在城市当期政策核算。")

    return {
        "ok": True,
        "version": v,
        "seats": spec["seats"],
        "layout": spec["layout"],
        "style": spec["style"],
        "price_wan": price,
        "payment_type": p,
        "trade_in": t,
        "city": city or "",
        "computable_monthly": computable_monthly,
        "lines": lines,
        "notes": notes,
        "source": "knowledge/03-版本配置与价格.md",
    }


def render_quote(result: dict) -> str:
    """把计算结果渲染成确定性 Markdown（不经过 LLM 生成）。"""
    if not result.get("ok"):
        return ""
    rows = "\n".join(
        f"| {x['item']} | {x['value']} | {x['tier']} |" for x in result["lines"]
    )
    notes = "\n".join(f"- {n}" for n in result["notes"])
    title = f"{result['version']}（{result['seats']} 座 · {result['layout']}）"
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
