"""Trace Store：逐请求、逐 span 落库（SQLite），让 Agent 的每一步可查、可聚合。

记录内容：
- traces：request_id / conversation_id / query / intent / 总耗时 / 首字延迟 / token / 护栏结果
- spans：router / plan / tool_call / reflection / generation / guardrail / rewrite 的耗时与数据

只依赖标准库；与 conversations.db 分开存（config.TRACE_DB）。
"""
from __future__ import annotations

import json
import sqlite3
import statistics
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from app import config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS traces (
    request_id          TEXT PRIMARY KEY,
    conversation_id     TEXT,
    user_id             TEXT DEFAULT '',
    query               TEXT,
    intent              TEXT DEFAULT '',
    started_at          REAL,
    ended_at            REAL,
    total_ms            REAL DEFAULT 0,
    ttft_ms             REAL,
    prompt_tokens       INTEGER DEFAULT 0,
    completion_tokens   INTEGER DEFAULT 0,
    tokens_estimated    INTEGER DEFAULT 0,
    guardrail_action    TEXT DEFAULT '',
    guardrail_violations TEXT DEFAULT '[]',
    created_at          REAL
);
CREATE TABLE IF NOT EXISTS spans (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id  TEXT NOT NULL,
    name        TEXT NOT NULL,
    started_at  REAL,
    duration_ms REAL,
    data        TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_spans_req ON spans(request_id, id);
CREATE INDEX IF NOT EXISTS idx_traces_created ON traces(created_at DESC);
"""


def _db_path() -> Path:
    return Path(config.TRACE_DB)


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
        conn.executescript(_SCHEMA)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(traces)")}
        if "user_id" not in cols:          # 升级前的轨迹库：补归属列
            conn.execute("ALTER TABLE traces ADD COLUMN user_id TEXT DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_traces_user_created ON traces(user_id, created_at DESC)")


class Tracer:
    """一次请求的轨迹收集器。"""

    def __init__(self, conversation_id: str | None = None, query: str = "", request_id: str | None = None,
                 user_id: str = ""):
        self.request_id = request_id or uuid.uuid4().hex[:12]
        self.conversation_id = conversation_id or ""
        self.user_id = user_id or ""
        self.query = query or ""
        self.intent = ""
        self.t0 = time.perf_counter()
        self.started_at = time.time()
        self.spans: list[dict] = []
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "estimated": False}
        self.ttft_ms: float | None = None
        self.guardrail_action = "pass"
        self.guardrail_violations: list[dict] = []
        self._first_content_seen = False

    # ---- span 记录 ----
    def add_span(self, name: str, duration_ms: float, data: dict | None = None) -> None:
        self.spans.append({
            "name": name,
            "started_at": self.started_at + (time.perf_counter() - self.t0) - duration_ms / 1000,
            "duration_ms": round(duration_ms, 2),
            "data": data or {},
        })

    @contextmanager
    def span(self, name: str, data: dict | None = None):
        """with tracer.span("router") as d: d["intent"] = ..."""
        d = dict(data or {})
        t = time.perf_counter()
        try:
            yield d
        finally:
            self.add_span(name, (time.perf_counter() - t) * 1000, d)

    def mark_first_content(self) -> None:
        if not self._first_content_seen:
            self._first_content_seen = True
            self.ttft_ms = round((time.perf_counter() - self.t0) * 1000, 2)

    def set_guardrail(self, action: str, violations: list[dict] | None = None) -> None:
        self.guardrail_action = action
        if violations:
            self.guardrail_violations = violations

    def finalize(self) -> None:
        try:
            init_db()
            total_ms = round((time.perf_counter() - self.t0) * 1000, 2)
            ended_at = time.time()
            with _db() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO traces (request_id, conversation_id, user_id, query, intent, started_at, ended_at, "
                    "total_ms, ttft_ms, prompt_tokens, completion_tokens, tokens_estimated, guardrail_action, "
                    "guardrail_violations, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        self.request_id, self.conversation_id, self.user_id, self.query[:500], self.intent,
                        self.started_at, ended_at, total_ms, self.ttft_ms,
                        int(self.usage.get("prompt_tokens", 0)), int(self.usage.get("completion_tokens", 0)),
                        1 if self.usage.get("estimated") else 0,
                        self.guardrail_action,
                        json.dumps(self.guardrail_violations, ensure_ascii=False),
                        self.started_at,
                    ),
                )
                conn.execute("DELETE FROM spans WHERE request_id = ?", (self.request_id,))
                for s in self.spans:
                    conn.execute(
                        "INSERT INTO spans (request_id, name, started_at, duration_ms, data) VALUES (?,?,?,?,?)",
                        (self.request_id, s["name"], s["started_at"], s["duration_ms"],
                         json.dumps(s["data"], ensure_ascii=False, default=str)),
                    )
        except Exception as e:  # noqa: BLE001 —— 轨迹写入失败不能影响主流程
            print(f"[trace] 落库失败: {e}")


# ---------------- 查询 / 聚合 ----------------

def _owner_filter(user_id: str | None) -> tuple[str, tuple]:
    return (" AND user_id = ?", (user_id,)) if user_id is not None else ("", ())


def get_trace(request_id: str, user_id: str | None = None) -> dict | None:
    init_db()
    cond, params = _owner_filter(user_id)
    with _db() as conn:
        row = conn.execute(f"SELECT * FROM traces WHERE request_id = ?{cond}",
                           (request_id, *params)).fetchone()
        if not row:
            return None
        spans = conn.execute(
            "SELECT name, started_at, duration_ms, data FROM spans WHERE request_id = ? ORDER BY id",
            (request_id,),
        ).fetchall()
    t = dict(row)
    try:
        t["guardrail_violations"] = json.loads(t.get("guardrail_violations") or "[]")
    except json.JSONDecodeError:
        t["guardrail_violations"] = []
    t["spans"] = []
    for s in spans:
        item = dict(s)
        try:
            item["data"] = json.loads(item.get("data") or "{}")
        except json.JSONDecodeError:
            item["data"] = {}
        t["spans"].append(item)
    return t


def _pct(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    vals = sorted(vals)
    idx = max(0, min(len(vals) - 1, int(len(vals) * p) - 1))
    return round(vals[idx], 2)


def summary(limit: int = 100, user_id: str | None = None) -> dict:
    """最近 N 条 trace 的聚合指标。"""
    init_db()
    cond, params = _owner_filter(user_id)
    with _db() as conn:
        rows = conn.execute(
            f"SELECT * FROM traces WHERE 1=1{cond} ORDER BY created_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    rows = [dict(r) for r in rows]
    if not rows:
        return {"count": 0, "total_ms_p50": None, "total_ms_p95": None, "ttft_ms_p50": None,
                "ttft_ms_p95": None, "avg_prompt_tokens": 0, "avg_completion_tokens": 0,
                "guardrail_hit_rate": None, "avg_spans": 0}
    totals = [r["total_ms"] or 0 for r in rows]
    ttfts = [r["ttft_ms"] for r in rows if r["ttft_ms"] is not None]
    hits = [1 for r in rows if (r.get("guardrail_action") or "pass") != "pass"]
    req_ids = [r["request_id"] for r in rows]
    span_counts: dict[str, int] = {}
    if req_ids:
        marks = ",".join("?" for _ in req_ids)
        with _db() as conn:
            span_counts = {
                r["request_id"]: r["c"] for r in conn.execute(
                    f"SELECT request_id, COUNT(*) c FROM spans WHERE request_id IN ({marks}) GROUP BY request_id",
                    req_ids).fetchall()
            }
    return {
        "count": len(rows),
        "total_ms_p50": _pct(totals, 0.50),
        "total_ms_p95": _pct(totals, 0.95),
        "ttft_ms_p50": _pct(ttfts, 0.50),
        "ttft_ms_p95": _pct(ttfts, 0.95),
        "avg_prompt_tokens": round(statistics.mean([r["prompt_tokens"] or 0 for r in rows]), 1),
        "avg_completion_tokens": round(statistics.mean([r["completion_tokens"] or 0 for r in rows]), 1),
        "guardrail_hit_rate": round(100 * len(hits) / len(rows), 1),
        "avg_spans": round(statistics.mean([span_counts.get(r["request_id"], 0) for r in rows]), 1),
    }


def list_traces(limit: int = 20, user_id: str | None = None) -> list[dict]:
    init_db()
    cond, params = _owner_filter(user_id)
    with _db() as conn:
        rows = conn.execute(
            "SELECT request_id, conversation_id, query, intent, total_ms, ttft_ms, prompt_tokens, "
            "completion_tokens, guardrail_action, created_at FROM traces WHERE 1=1"
            f"{cond} ORDER BY created_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def claim_orphan_traces(user_id: str) -> int:
    """把升级前未归属的轨迹认领给指定账号（仅首个注册账号调用）。"""
    init_db()
    with _db() as conn:
        cur = conn.execute("UPDATE traces SET user_id = ? WHERE user_id = '' OR user_id IS NULL", (user_id,))
    return cur.rowcount


# ---------------- 知识库缺口看板 ----------------

_GAP_INTENTS = ("product_qa", "compare")
_GUARD_ACTIONS = ("rewrite", "blocked")


def knowledge_gaps(limit: int = 300, user_id: str | None = None) -> dict:
    """最近 N 轮里克出「知识缺口」的问题聚合，供管理员补充资料。

    缺口口径（只统计需要检索证据的 product_qa / compare；quote 是确定性计算、
    chitchat 不查库，不参与）：
    - no_evidence：product_qa 证据数为 0；或 compare 本地 kb 命中为 0
    - web_only：compare 本地 0 命中、靠联网补答（web_chars > 0）
    - guardrail：护栏动过手（rewrite 改写 / blocked 拦截）

    证据数取自 spans：generation.evidence_count，compare 优先 parallel_retrieval.kb_hits。
    历史 trace 若没有对应 span（无法判断），不臆测、不计入。
    """
    try:
        limit = max(1, min(int(limit or 300), 1000))
    except (TypeError, ValueError):
        limit = 300
    init_db()
    cond, params = _owner_filter(user_id)
    with _db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT request_id, query, intent, guardrail_action, created_at FROM traces "
            f"WHERE 1=1{cond} ORDER BY created_at DESC LIMIT ?", (*params, limit)).fetchall()]
        evidence: dict[str, dict] = {}
        req_ids = [r["request_id"] for r in rows]
        if req_ids:
            marks = ",".join("?" for _ in req_ids)
            for s in conn.execute(
                f"SELECT request_id, name, data FROM spans WHERE request_id IN ({marks}) "
                "AND name IN ('generation', 'parallel_retrieval')", req_ids).fetchall():
                try:
                    d = json.loads(s["data"] or "{}")
                except (TypeError, ValueError):
                    continue
                cur = evidence.setdefault(s["request_id"], {})
                if s["name"] == "generation" and isinstance(d.get("evidence_count"), int):
                    cur["evidence"] = d["evidence_count"]
                elif s["name"] == "parallel_retrieval":
                    if isinstance(d.get("kb_hits"), int):
                        cur["kb_hits"] = d["kb_hits"]
                    if isinstance(d.get("web_chars"), int):
                        cur["web_chars"] = d["web_chars"]

    groups: dict[str, dict] = {}
    totals = {"requests": len(rows), "no_evidence": 0, "web_fallback": 0, "guardrail": 0, "gap_queries": 0}
    for r in rows:
        intent = (r.get("intent") or "").strip()
        action = (r.get("guardrail_action") or "pass").strip()
        info = evidence.get(r["request_id"], {})
        no_ev = web_fb = False
        if intent == "product_qa":
            no_ev = info.get("evidence") == 0
        elif intent == "compare":
            kb = info.get("kb_hits")
            if kb is None:
                kb = info.get("evidence")
            no_ev = kb == 0
            web_fb = no_ev and (info.get("web_chars") or 0) > 0
        guard = action in _GUARD_ACTIONS
        if not (no_ev or guard):
            continue
        if no_ev:
            totals["no_evidence"] += 1
        if web_fb:
            totals["web_fallback"] += 1
        if guard:
            totals["guardrail"] += 1
        q = " ".join((r.get("query") or "").split())
        if not q:
            continue
        key = q.lower()[:200]
        g = groups.get(key)
        if g is None:
            g = groups[key] = {
                "query": q[:140], "count": 0, "no_evidence": 0, "web_only": 0, "guardrail": 0,
                "intents": [], "last_at": r.get("created_at"), "request_id": r["request_id"],
            }
        g["count"] += 1
        if no_ev:
            g["no_evidence"] += 1
        if web_fb:
            g["web_only"] += 1
        if guard:
            g["guardrail"] += 1
        if intent and intent not in g["intents"]:
            g["intents"].append(intent)
        ts = r.get("created_at") or 0
        if ts > (g.get("last_at") or 0):
            g["last_at"] = ts
            g["request_id"] = r["request_id"]

    totals["gap_queries"] = len(groups)
    gaps = sorted(groups.values(),
                  key=lambda g: (-(g["no_evidence"] + g["guardrail"]), -g["count"], -(g["last_at"] or 0)))[:50]
    return {
        "window": len(rows), "limit": limit, "totals": totals, "gaps": gaps,
        "since": rows[-1]["created_at"] if rows else None,
    }
