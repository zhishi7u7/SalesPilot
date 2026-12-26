"""车型包（pack）：把品牌、知识库目录、报价数据、护栏词表、路由词表从代码里解耦。

目录结构：
  packs/<pack_id>/pack.json         车型包配置（品牌/知识目录/集合名/报价/护栏/路由/prompt）
  packs/<pack_id>/knowledge/*.md    该车型包的知识库文档（es9 复用根目录 knowledge/）

选择方式：环境变量 SALES_PACK=<pack_id>，默认 es9（与历史版本完全兼容）。
运行时可调用 activate(pack_id) 切换（评测多车型包时按包分组切换），切换后需调用
app.rag.reset_runtime() 清理检索缓存。新车型包必须明确标注是否为合成演示数据。
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
PACKS_DIR = BASE_DIR / "packs"
DEFAULT_PACK = "es9"
_active: dict | None = None


def _resolve_knowledge(pack_id: str, raw: str) -> str:
    p = Path(raw)
    if p.is_absolute():
        return str(p)
    # 非默认车型包优先解析到自己的 packs/<id>/ 目录，避免根目录同名 knowledge/ 串包
    if pack_id != DEFAULT_PACK:
        local = PACKS_DIR / pack_id / p
        if local.exists():
            return str(local)
    cand = BASE_DIR / p
    if cand.exists():
        return str(cand)
    return str(PACKS_DIR / pack_id / p)


def available_packs() -> list[dict]:
    out = []
    if not PACKS_DIR.exists():
        return out
    for d in sorted(PACKS_DIR.iterdir()):
        f = d / "pack.json"
        if f.is_file():
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            out.append({"id": data.get("id", d.name), "brand": data.get("brand", ""),
                        "demo": bool(data.get("demo")), "official": bool(data.get("official", not data.get("demo"))),
                        "description": data.get("description", "")})
    return out


def _load(pack_id: str) -> dict:
    f = PACKS_DIR / pack_id / "pack.json"
    if not f.is_file():
        raise ValueError(f"未知车型包: {pack_id}（可选: {', '.join(p['id'] for p in available_packs())}）")
    pack = json.loads(f.read_text(encoding="utf-8"))
    pack.setdefault("id", pack_id)
    pack["knowledge_dir"] = _resolve_knowledge(pack_id, pack.get("knowledge_dir", f"packs/{pack_id}/knowledge"))
    pack.setdefault("collection", "sales_knowledge" if pack_id == DEFAULT_PACK else f"sales_knowledge_{pack_id}")
    pack.setdefault("demo", False)
    pack.setdefault("official", not pack["demo"])
    return pack


def activate(pack_id: str | None = None, env_overrides: bool = False) -> dict:
    """激活车型包并把品牌/知识目录/集合名写回 app.config。

    env_overrides=True 仅用于默认 es9：保留 BRAND_NAME / KNOWLEDGE_DIR / COLLECTION_NAME 环境变量覆盖能力。
    非默认车型包一律以 pack.json 为准，避免根目录 .env 里的 ES9 配置串到别的车型。
    """
    global _active
    pack_id = (pack_id or DEFAULT_PACK).strip() or DEFAULT_PACK
    pack = _load(pack_id)
    _active = pack
    from app import config
    config.SALES_PACK = pack["id"]
    config.PACK = pack
    if env_overrides:
        config.BRAND_NAME = os.environ.get("BRAND_NAME") or pack["brand"]
        config.KNOWLEDGE_DIR = os.environ.get("KNOWLEDGE_DIR") or pack["knowledge_dir"]
        config.COLLECTION_NAME = os.environ.get("COLLECTION_NAME") or pack["collection"]
    else:
        config.BRAND_NAME = pack["brand"]
        config.KNOWLEDGE_DIR = pack["knowledge_dir"]
        config.COLLECTION_NAME = pack["collection"]
    return pack


def active() -> dict:
    if _active is None:
        return activate(os.environ.get("SALES_PACK", DEFAULT_PACK), env_overrides=False)
    return _active


def current_id() -> str:
    return active()["id"]


def is_demo() -> bool:
    return bool(active().get("demo"))


def _section(name: str) -> dict:
    return copy.deepcopy(active().get(name) or {})


def quote_config() -> dict:
    return _section("quote")


def guardrail_config() -> dict:
    return _section("guardrails")


def router_config() -> dict:
    return _section("router")


def prompt_config() -> dict:
    return _section("prompt")


def profile_competitors() -> list[str]:
    return list(active().get("profile_competitors") or [])


def source_label(source: str) -> str:
    """把证据来源路径统一成短名（用于 trace/引用展示）。"""
    return Path(source or "").name
