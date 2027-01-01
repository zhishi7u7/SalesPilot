"""会话与消息持久化：SQLite（Python 标准库，零额外依赖）。

表结构
------
conversations  会话元信息：标题 / 创建时间 / 最近更新时间 / 消息数
               以及 user_id（归属账号；空串代表升级前遗留的匿名会话）
messages       消息明细：用户提问、助手回答，附带模型思考过程与检索轨迹

设计约定
--------
- 标题默认取首条用户提问的截断文本，之后可由用户重命名
- 删除会话级联删除消息（外键 + PRAGMA foreign_keys=ON）
- 每次操作独立开连接：FastAPI 的同步端点跑在线程池里，避免连接跨线程复用
- 时间统一存 Unix 秒（float），前端自行按本地时区格式化
- 所有读写函数都接受可选的 user_id：传了即按账号隔离（server.py 始终传），
  不传保持单用户旧行为（单元测试 / AUTH_ENABLED=0 兼容）
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from app import config

DB_PATH = Path(config.CONVERSATION_DB)
TITLE_MAX = 26
RENAME_MAX = 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id            TEXT PRIMARY KEY,
    title         TEXT    NOT NULL,
    created_at    REAL    NOT NULL,
    updated_at    REAL    NOT NULL,
    message_count INTEGER NOT NULL DEFAULT 0,
    user_id       TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT    NOT NULL,
    role            TEXT    NOT NULL,
    content         TEXT    NOT NULL DEFAULT '',
    reasoning       TEXT    NOT NULL DEFAULT '',
    trace           TEXT    NOT NULL DEFAULT '[]',
    created_at      REAL    NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_conv  ON messages(conversation_id, id);
"""


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def _db():
    """短连接上下文：正常结束提交，异常回滚，无论如何关闭。"""
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """建表（幂等）+ 旧库补 user_id 列，并开启 WAL 提升并发读写表现。"""
    with _db() as conn:
        conn.executescript(_SCHEMA)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(conversations)")}
        if "user_id" not in cols:      # 升级前的库：补列，历史会话归为空串（待首次注册账号认领）
            conn.execute("ALTER TABLE conversations ADD COLUMN user_id TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_conv_updated ON conversations(updated_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_conv_user_updated ON conversations(user_id, updated_at DESC)")
        conn.execute("PRAGMA journal_mode = WAL")


def _now() -> float:
    return time.time()


# ---------------- 标题 ----------------

def derive_title(text: str) -> str:
    """由首条提问推导会话标题：压缩空白、去掉列表/标题前缀，超长截断。"""
    t = re.sub(r"\s+", " ", (text or "").strip())
    t = re.sub(r"^[#>*\-\s]+", "", t)
    if not t:
        return "新对话"
    return t[:TITLE_MAX] + ("…" if len(t) > TITLE_MAX else "")


# ---------------- 会话 CRUD ----------------

def _owner_filter(user_id: str | None) -> tuple[str, tuple]:
    """拼接归属条件：user_id 为 None 表示不隔离（旧行为）。"""
    return (" AND user_id = ?", (user_id,)) if user_id is not None else ("", ())


def create_conversation(title: str | None = None, user_id: str = "") -> dict:
    cid = uuid.uuid4().hex[:12]
    ts = _now()
    t = (title or "").strip() or "新对话"
    with _db() as conn:
        conn.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at, message_count, user_id) "
            "VALUES (?, ?, ?, ?, 0, ?)",
            (cid, t, ts, ts, user_id or ""),
        )
    return {"id": cid, "title": t, "created_at": ts, "updated_at": ts, "message_count": 0,
            "user_id": user_id or ""}


def get_conversation(cid: str | None, user_id: str | None = None) -> dict | None:
    if not cid:
        return None
    cond, params = _owner_filter(user_id)
    with _db() as conn:
        row = conn.execute(f"SELECT * FROM conversations WHERE id = ?{cond}", (cid, *params)).fetchone()
    return dict(row) if row else None


def list_conversations(limit: int = 300, user_id: str | None = None, q: str | None = None) -> list[dict]:
    """按最近更新时间倒序返回，供侧边栏渲染历史记录。

    q 非空时按「标题或任意一条消息内容」模糊过滤（侧边栏历史搜索）。
    """
    cond, params = _owner_filter(user_id)
    conds, args = ["1=1" + cond], list(params)
    if q:
        conds.append("(title LIKE ? OR id IN (SELECT DISTINCT conversation_id FROM messages WHERE content LIKE ?))")
        like = f"%{q}%"
        args += [like, like]
    with _db() as conn:
        rows = conn.execute(
            f"SELECT * FROM conversations WHERE {' AND '.join(conds)} ORDER BY updated_at DESC LIMIT ?",
            (*args, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def rename_conversation(cid: str, title: str, user_id: str | None = None) -> bool:
    t = re.sub(r"\s+", " ", (title or "").strip())[:RENAME_MAX]
    if not t:
        return False
    cond, params = _owner_filter(user_id)
    with _db() as conn:
        cur = conn.execute(f"UPDATE conversations SET title = ? WHERE id = ?{cond}", (t, cid, *params))
    return cur.rowcount > 0


def delete_conversation(cid: str, user_id: str | None = None) -> bool:
    cond, params = _owner_filter(user_id)
    with _db() as conn:
        cur = conn.execute(f"DELETE FROM conversations WHERE id = ?{cond}", (cid, *params))
    return cur.rowcount > 0


def claim_orphan_conversations(user_id: str) -> int:
    """把升级前未归属的会话认领给指定账号（仅首个注册账号调用）。"""
    with _db() as conn:
        cur = conn.execute(
            "UPDATE conversations SET user_id = ? WHERE user_id = ''", (user_id,))
    return cur.rowcount


# ---------------- 消息 ----------------

def add_message(cid: str, role: str, content: str = "", reasoning: str = "",
                trace: list | None = None) -> None:
    """写入一条消息，并同步会话的 updated_at 与 message_count。"""
    ts = _now()
    with _db() as conn:
        conn.execute(
            "INSERT INTO messages (conversation_id, role, content, reasoning, trace, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (cid, role, content or "", reasoning or "",
             json.dumps(trace or [], ensure_ascii=False), ts),
        )
        conn.execute(
            "UPDATE conversations SET updated_at = ?, message_count = message_count + 1 WHERE id = ?",
            (ts, cid),
        )


def list_messages(cid: str) -> list[dict]:
    """按时间正序返回会话全部消息，trace 自动反序列化为对象。"""
    with _db() as conn:
        rows = conn.execute(
            "SELECT id, role, content, reasoning, trace, created_at FROM messages "
            "WHERE conversation_id = ? ORDER BY id",
            (cid,),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        try:
            item["trace"] = json.loads(item.get("trace") or "[]")
        except (json.JSONDecodeError, TypeError):
            item["trace"] = []
        out.append(item)
    return out


def recent_history(cid: str | None, limit: int | None = None) -> list[dict]:
    """取最近 N 条非空消息作为多轮上下文，按时间正序返回。

    在写入本轮用户提问之前调用，拿到的就是「上一轮为止」的历史。
    """
    if not cid:
        return []
    limit = limit or config.HISTORY_MESSAGES
    with _db() as conn:
        rows = conn.execute(
            "SELECT role, content FROM messages "
            "WHERE conversation_id = ? AND TRIM(content) <> '' "
            "ORDER BY id DESC LIMIT ?",
            (cid, limit),
        ).fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
