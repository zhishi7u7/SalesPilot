"""customer_note：轻量结构化客户笔记（structured note-taking）。

只记录用户**明确说过**的槽位，不推断、不补全；每轮抽取后 upsert 到 SQLite，
冲突时保留新值并把旧值写入历史表。注入 prompt 时只放紧凑的已确认槽位。
"""
from __future__ import annotations

from app import packs


import json
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from app import config

SLOTS = ["预算", "意向版本", "座位数", "家庭人数", "置换", "竞品", "关注点", "购车阶段", "城市"]
SLOT_DESC = {
    "预算": "购车预算，如 25 万",
    "意向版本": "明确提到的版本，如 Pro / Max / 旅行者 Pro / 旅行者 Max",
    "座位数": "明确要求的座位数，如 6 座 / 7 座",
    "家庭人数": "家庭常住人口，如 6 口人",
    "置换": "是否有旧车置换",
    "竞品": "提到的竞品车型，如 理想 L8 / 问界 M7 / 比亚迪唐",
    "关注点": "用户在意的点，如 续航 / 油耗 / 第三排 / 安全 / 智驾",
    "购车阶段": "如 了解中 / 对比中 / 准备到店 / 已试驾",
    "城市": "用户提到的所在城市",
}

_PROFILE_TOOL = {
    "type": "function",
    "function": {
        "name": "save_customer_slots",
        "description": "从用户本轮发言中抽取客户明确说过的购车相关槽位；没说的槽位不要填。",
        "parameters": {
            "type": "object",
            "properties": {k: {"type": "string", "description": SLOT_DESC[k]} for k in SLOTS},
            "required": [],
        },
    },
}

_CUE = re.compile(r"(预算|万|座|口人|置换|旧车|换车|对比|竞品|理想|问界|比亚迪|唐|零跑|汉兰达|途昂|续航|油耗|空间|第三排|安全|智驾|质保|充电|快充|保养|保值|动力|关注|担心|考虑|想买|准备|到店|试驾|订车|下订|城市|北京|上海|广州|深圳|杭州|成都|重庆|武汉|西安|南京|苏州|天津|郑州|长沙)")

_COMPETITORS = ["理想 L8", "理想 L7", "理想 L6", "理想", "问界 M7", "问界 M9", "问界", "比亚迪唐", "唐 DM-i", "唐DM-i", "零跑 C16", "零跑", "汉兰达", "途昂", "向往 S9", "向往S9"]
_CITIES = ["北京", "上海", "广州", "深圳", "杭州", "成都", "重庆", "武汉", "西安", "南京", "苏州", "天津", "郑州", "长沙", "东莞", "佛山", "青岛", "济南", "合肥", "福州", "厦门", "昆明", "南宁", "贵阳", "太原", "石家庄", "沈阳", "大连", "哈尔滨", "长春", "南昌", "温州", "宁波", "无锡", "常州", "珠海", "中山", "惠州", "海口", "兰州"]


def _db_path() -> Path:
    return Path(config.CONVERSATION_DB)


@contextmanager
def _db():
    p = _db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with _db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS customer_profiles (
                conversation_id TEXT NOT NULL,
                slot            TEXT NOT NULL,
                value           TEXT NOT NULL,
                updated_at      REAL NOT NULL,
                PRIMARY KEY (conversation_id, slot)
            );
            CREATE TABLE IF NOT EXISTS customer_profile_history (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                slot            TEXT NOT NULL,
                old_value       TEXT NOT NULL,
                new_value       TEXT NOT NULL,
                changed_at      REAL NOT NULL
            );
            """
        )


def _norm_slot(slot: str) -> str | None:
    s = (slot or "").strip()
    if s in SLOTS:
        return s
    # 容错：模型可能用近义名称
    alias = {"预算范围": "预算", "版本": "意向版本", "车型": "意向版本", "座位": "座位数",
             "座位布局": "座位数", "人数": "家庭人数", "竞品车型": "竞品", "关注点/痛点": "关注点",
             "阶段": "购车阶段"}
    return alias.get(s)


def update_profile(cid: str | None, slots: dict) -> dict:
    """upsert 槽位；空值忽略。返回本次实际更新的槽位。"""
    if not cid or not slots:
        return {}
    now = time.time()
    changed = {}
    with _db() as conn:
        for raw_k, raw_v in slots.items():
            k = _norm_slot(raw_k)
            if not k:
                continue
            v = str(raw_v or "").strip()
            if not v or v.lower() in ("unknown", "none", "未知", "未提及"):
                continue
            row = conn.execute(
                "SELECT value FROM customer_profiles WHERE conversation_id=? AND slot=?",
                (cid, k),
            ).fetchone()
            old = row["value"] if row else None
            if old == v:
                continue
            if old is not None:
                conn.execute(
                    "INSERT INTO customer_profile_history (conversation_id, slot, old_value, new_value, changed_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (cid, k, old, v, now),
                )
            conn.execute(
                "INSERT INTO customer_profiles (conversation_id, slot, value, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(conversation_id, slot) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (cid, k, v, now),
            )
            changed[k] = v
    return changed


def get_profile(cid: str | None) -> dict:
    if not cid:
        return {}
    try:
        with _db() as conn:
            rows = conn.execute(
                "SELECT slot, value, updated_at FROM customer_profiles WHERE conversation_id=? ORDER BY updated_at",
                (cid,),
            ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {r["slot"]: r["value"] for r in rows}


def clear_profile(cid: str | None) -> bool:
    if not cid:
        return False
    with _db() as conn:
        cur = conn.execute("DELETE FROM customer_profiles WHERE conversation_id=?", (cid,))
    return cur.rowcount > 0


def format_profile(profile: dict | None) -> str:
    """渲染成紧凑文本（≤150 字左右），供 prompt 注入。"""
    if not profile:
        return ""
    order = [s for s in SLOTS if s in profile]
    parts = [f"{k}：{profile[k]}" for k in order]
    return "；".join(parts)


def extract_slots_rules(text: str) -> dict:
    """确定性规则抽取（高精度、零成本）；抽不到的交给 LLM 兜底。"""
    t = (text or "").strip()
    out: dict[str, str] = {}
    if not t:
        return out

    # 预算
    m = re.search(r"(?:预算|预算大概|预算在|预算约|准备|打算|想花|控制在|手里有)\s*(?:在|大概|约|左右|有)?\s*(\d+(?:\.\d+)?)\s*(?:万|w|W)", t)
    if not m:
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:万|w|W)\s*(?:左右|以内|预算|上下)", t)
    if m:
        out["预算"] = f"{m.group(1)} 万"

    # 座位数
    m = re.search(r"([六七八678])\s*座", t)
    if m:
        cn = {"六": "6", "七": "7", "八": "8"}
        out["座位数"] = f"{cn.get(m.group(1), m.group(1))} 座"

    # 家庭人数
    m = re.search(r"(?:家里|全家|一家|家庭)?\s*([三四五六七八345678])\s*(?:口人|口|个人|人)", t)
    if m:
        cn = {"三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8"}
        out["家庭人数"] = f"{cn.get(m.group(1), m.group(1))} 人"

    # 置换
    if re.search(r"(不置换|没有旧车|没旧车|无旧车|不换车)", t):
        out["置换"] = "无置换"
    elif re.search(r"(置换|旧车|换车|有一辆旧车|油车换)", t):
        out["置换"] = "考虑置换"

    # 竞品
    comps = []
    competitors = packs.profile_competitors() or _COMPETITORS
    for c in competitors:
        if c in t:
            name = c.replace(" ", "")
            if name not in comps:
                comps.append(name)
    if comps:
        # 去重：已有「理想L8」时不再保留泛化的「理想」
        comps = [c for c in comps if not any(c != o and c in o for o in comps)]
        out["竞品"] = "、".join(comps[:3])

    # 关注点
    focus_keys = ["续航", "油耗", "空间", "第三排", "安全", "智驾", "智能座舱", "质保", "充电", "快充", "保养", "保值", "动力", "舒适", "配置", "价格"]
    focus = [k for k in focus_keys if k in t]
    if focus:
        out["关注点"] = "、".join(focus[:4])

    # 意向版本（只在明确提到版本词时记录）
    if re.search(r"(旅行者|Pro|Max|顶配|入门)", t, re.I):
        m = re.search(r"((?:旅行者\s*)?(?:2\.0T\s*)?(?:143km\s*)?(?:Pro|Max)|旅行者(?:版)?|顶配|入门)", t, re.I)
        if m:
            out["意向版本"] = m.group(1).strip()

    # 购车阶段
    for kw, stage in [("已试驾", "已试驾"), ("试驾", "考虑试驾"), ("到店", "准备到店"), ("下订", "准备下订"), ("订车", "准备下订"), ("对比", "对比中"), ("考虑", "了解中"), ("想买", "了解中")]:
        if kw in t:
            out["购车阶段"] = stage
            break

    # 城市
    for c in _CITIES:
        if c in t:
            out["城市"] = c
            break
    return out


def extract_slots_llm(text: str, history: list | None = None) -> dict:
    """LLM function calling 抽取兜底；失败返回空 dict。"""
    from app.llm import chat_tools

    hist = ""
    if history:
        hist = "\n".join(f"{'用户' if m.get('role') == 'user' else '助手'}: {(m.get('content') or '')[:200]}" for m in history[-4:])
    prompt = f"""从下面这轮用户发言中抽取客户明确说过的购车槽位。只填用户说过的，没说的不要填，不要推断。
## 最近对话（仅帮助理解指代）
{hist or "（无）"}

## 用户本轮发言
{text}
"""
    try:
        calls, _ = chat_tools(prompt, [_PROFILE_TOOL])
        if calls:
            args = calls[0].get("args", {}) or {}
            return {k: str(v).strip() for k, v in args.items() if v and str(v).strip()}
    except Exception:  # noqa: BLE001
        pass
    return {}


def update_from_message(cid: str | None, text: str, history: list | None = None) -> dict:
    """每轮入口调用：规则抽取 → 有线索但规则没抽到再用 LLM 兜底 → upsert。"""
    if not cid or not config.PROFILE_ENABLED:
        return {}
    slots = extract_slots_rules(text)
    if not slots and _CUE.search(text or ""):
        slots = extract_slots_llm(text, history)
    if not slots:
        return {}
    return update_profile(cid, slots)


def snapshot(cid: str | None) -> dict:
    """给 API / 调试用：槽位 + 历史版本。"""
    if not cid:
        return {"slots": {}, "history": []}
    try:
        with _db() as conn:
            slots = {r["slot"]: r["value"] for r in conn.execute(
                "SELECT slot, value FROM customer_profiles WHERE conversation_id=?", (cid,)).fetchall()}
            hist = [dict(r) for r in conn.execute(
                "SELECT slot, old_value, new_value, changed_at FROM customer_profile_history WHERE conversation_id=? ORDER BY id", (cid,)).fetchall()]
    except sqlite3.OperationalError:
        return {"slots": {}, "history": []}
    return {"slots": slots, "history": hist}
