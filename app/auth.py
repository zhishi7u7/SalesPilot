"""账号体系：注册、登录、会话 Cookie 与密码哈希（仅 Python 标准库）。

安全设计
--------
- 密码永不明文落库：hashlib.scrypt（N=16384, r=8, p=1, 16 字节随机盐），
  校验用 hmac.compare_digest 常量时间比较；数据库里只存 `scrypt$N$r$p$salt$hash`。
- 会话 Token 只在 Set-Cookie 里出现一次，库里只存 SHA-256 摘要；
  即使账号库泄露，也无法直接拿摘要当 Cookie 登录。
- Cookie：HttpOnly（JS 读不到）+ SameSite=Lax（跨站 POST 不带 Cookie）+ Path=/；
  HTTPS 部署时设 AUTH_COOKIE_SECURE=1 追加 Secure。
- 登录失败节流：同一 IP+用户名 5 分钟内失败 8 次，或同一 IP 失败 40 次即暂时锁定（内存计数，单进程）。
- 用户名不区分大小写唯一；注册冲突统一返回 409，登录失败统一返回「用户名或密码错误」，
  不向调用方区分「用户不存在」与「密码错误」。
- 角色：admin / sales。首个注册用户自动为 admin；老库升级时最早注册的用户升为 admin。
- 会话有公开 sid（只用于设备管理接口，不能当 Cookie 用）；Cookie 仍只携带随机 token，
  库里只存 token 的 SHA-256 摘要。
- 账号禁用后所有会话立即失效且无法登录；改密/重置密码会吊销相应会话。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from app import config

COOKIE_NAME = "sp_session"

# 用户名：1-32 位，中文 / 英文字母 / 数字 / _ . - @ +，且至少含一个文字或数字
# 允许 @ + 是为了直接支持邮箱、手机号作为账号；不允许空格和控制字符
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.@+\-\u4e00-\u9fff]{1,32}$")
_HAS_WORD_RE = re.compile(r"[A-Za-z0-9\u4e00-\u9fff]")
_DISPLAY_MAX = 24
_PASSWORD_MIN = 6
_PASSWORD_MAX = 72

# scrypt 参数：约 16MB 内存、单次 ~20ms，兼顾安全与本地登录体验
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_SCRYPT_MAXMEM = 64 * 1024 * 1024


class AuthError(Exception):
    """带 HTTP 状态码与机器可读 code 的业务错误，由 server.py 转成 JSON 响应。"""

    def __init__(self, message: str, status: int = 400, code: str = "auth_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


# ---------------- 数据库 ----------------

ROLES = ("admin", "sales")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id             TEXT PRIMARY KEY,
    username       TEXT NOT NULL,
    username_lower TEXT NOT NULL UNIQUE,
    display_name   TEXT NOT NULL DEFAULT '',
    password_hash  TEXT NOT NULL,
    created_at     REAL NOT NULL,
    last_login_at  REAL,
    role           TEXT NOT NULL DEFAULT 'sales',
    disabled       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    sid        TEXT NOT NULL DEFAULT '',
    user_id    TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    user_agent TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id    TEXT NOT NULL DEFAULT '',
    actor_name  TEXT NOT NULL DEFAULT '',
    action      TEXT NOT NULL,
    target      TEXT NOT NULL DEFAULT '',
    detail      TEXT NOT NULL DEFAULT '',
    ip          TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_exp  ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_audit_time    ON audit_logs(created_at DESC);
"""


def _db_path() -> Path:
    return Path(config.AUTH_DB)


@contextmanager
def _db():
    p = _db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def init_db() -> None:
    """建表（幂等）+ 老库补列迁移 + 清理过期会话。

    迁移规则：
    - users 补 role / disabled；若库里一个管理员都没有，把最早注册的用户升为 admin，
      其余保持 sales（现有单用户库升级后原账号自然成为管理员）。
    - sessions 补公开 sid，旧行用随机值回填；sid 只用于设备管理，不参与认证。
    """
    with _db() as conn:
        conn.executescript(_SCHEMA)
        _ensure_column(conn, "users", "role", "TEXT NOT NULL DEFAULT 'sales'")
        _ensure_column(conn, "users", "disabled", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "sessions", "sid", "TEXT NOT NULL DEFAULT ''")
        # 旧会话没有 sid：逐行回填（ALTER 不能加 UNIQUE，这里用唯一索引约束新数据）
        rows = conn.execute("SELECT token_hash FROM sessions WHERE sid = ''").fetchall()
        for r in rows:
            conn.execute("UPDATE sessions SET sid = ? WHERE token_hash = ?",
                         (secrets.token_hex(8), r["token_hash"]))
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_sid ON sessions(sid)")
        admins = conn.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin'").fetchone()["c"]
        if admins == 0:
            first = conn.execute(
                "SELECT id FROM users ORDER BY created_at ASC, id ASC LIMIT 1").fetchone()
            if first:
                conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (first["id"],))
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (time.time(),))


# ---------------- 密码哈希 ----------------

def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R,
                        p=_SCRYPT_P, dklen=_SCRYPT_DKLEN, maxmem=_SCRYPT_MAXMEM)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${dk.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        algo, n_s, r_s, p_s, salt_hex, hash_hex = (stored or "").split("$")
        if algo != "scrypt":
            return False
        n, r, p = int(n_s), int(r_s), int(p_s)
        # 防止被篡改的超大参数拖垮进程
        if n > 2 ** 16 or r > 16 or p > 4:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p,
                            dklen=len(expected), maxmem=_SCRYPT_MAXMEM)
        return hmac.compare_digest(dk, expected)
    except (ValueError, TypeError):
        return False


# 用户不存在时也跑一次同样代价的校验，避免通过响应时间枚举用户名
_DUMMY_HASH = _hash_password("not-a-real-password-123")


# ---------------- 校验 ----------------

def validate_username(username: str) -> str:
    u = (username or "").strip()
    if not u:
        raise AuthError("请输入用户名", 400, "invalid_username")
    if not _USERNAME_RE.match(u) or not _HAS_WORD_RE.search(u):
        raise AuthError("用户名需为 1-32 位中文、字母、数字或 _ . - @ +（支持邮箱/手机号），不能有空格",
                        400, "invalid_username")
    return u


def validate_password(password: str) -> str:
    p = password or ""
    if len(p) < _PASSWORD_MIN or len(p) > _PASSWORD_MAX:
        raise AuthError(f"密码长度需为 {_PASSWORD_MIN}-{_PASSWORD_MAX} 位", 400, "invalid_password")
    if not p.strip():
        raise AuthError("密码不能全是空格", 400, "invalid_password")
    return p


def _clean_display_name(display_name: str | None, fallback: str) -> str:
    d = re.sub(r"\s+", " ", (display_name or "").strip())
    if not d:
        return fallback
    if len(d) > _DISPLAY_MAX:
        raise AuthError(f"昵称最长 {_DISPLAY_MAX} 个字符", 400, "invalid_display_name")
    return d


# ---------------- 用户 ----------------

def _public(row: sqlite3.Row | dict) -> dict:
    keys = row.keys()
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"] or row["username"],
        "role": row["role"] if "role" in keys and row["role"] else "sales",
        "disabled": bool(row["disabled"]) if "disabled" in keys else False,
        "created_at": row["created_at"],
        "last_login_at": row["last_login_at"] if "last_login_at" in keys else None,
    }


def local_user() -> dict:
    """AUTH_ENABLED=0 时使用的单用户身份（兼容本地离线/评测），拥有管理员权限。"""
    return {"id": "local", "username": "local", "display_name": "本地用户",
            "role": "admin", "disabled": False, "created_at": 0.0, "last_login_at": None}


def get_user(user_id: str) -> dict | None:
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _public(row) if row else None


def count_users() -> int:
    with _db() as conn:
        row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
    return int(row["c"]) if row else 0


def register(username: str, password: str, display_name: str | None = None) -> dict:
    """创建账号并返回公开字段。用户名重复 / 参数不合法时抛 AuthError。"""
    u = validate_username(username)
    p = validate_password(password)
    d = _clean_display_name(display_name, u)
    uid = "u_" + secrets.token_hex(8)
    now = time.time()
    try:
        with _db() as conn:
            # 首个注册用户自动成为管理员；之后注册的一律 sales
            n = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
            role = "admin" if n == 0 else "sales"
            conn.execute(
                "INSERT INTO users (id, username, username_lower, display_name, password_hash, "
                "created_at, role) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (uid, u, u.lower(), d, _hash_password(p), now, role),
            )
    except sqlite3.IntegrityError as e:
        raise AuthError("用户名已被注册，换一个试试", 409, "username_taken") from e
    return get_user(uid)


def authenticate(username: str, password: str) -> dict | None:
    """校验用户名 + 密码；成功返回公开用户字段，失败返回 None（不区分原因）。"""
    uname = (username or "").strip().lower()
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username_lower = ?", (uname,)).fetchone()
    if not row:
        _verify_password(password or "", _DUMMY_HASH)
        return None
    if not _verify_password(password or "", row["password_hash"]):
        return None
    if row["disabled"]:
        # 密码正确才告知「已禁用」，错误密码仍走统一失败，避免枚举账号状态
        raise AuthError("账号已被管理员禁用，请联系管理员", 403, "account_disabled")
    now = time.time()
    with _db() as conn:
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, row["id"]))
    return get_user(row["id"])


# ---------------- 会话 ----------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(user_id: str, user_agent: str = "") -> dict:
    """签发新的会话 Token；返回明文 token（只交给 Set-Cookie）、公开 sid 与过期时间。"""
    token = secrets.token_urlsafe(32)
    sid = secrets.token_hex(8)
    now = time.time()
    expires_at = now + config.AUTH_SESSION_DAYS * 86400
    with _db() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        conn.execute(
            "INSERT INTO sessions (token_hash, sid, user_id, created_at, expires_at, user_agent) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (_token_hash(token), sid, user_id, now, expires_at, (user_agent or "")[:240]),
        )
    return {"token": token, "sid": sid, "created_at": now, "expires_at": expires_at}


def get_user_by_token(token: str | None) -> dict | None:
    """按 Cookie Token 取当前用户；不存在 / 过期 / 已禁用返回 None。"""
    if not token or len(token) > 256:
        return None
    th = _token_hash(token)
    now = time.time()
    with _db() as conn:
        row = conn.execute(
            "SELECT u.*, s.expires_at AS session_expires_at FROM sessions s "
            "JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
            (th,),
        ).fetchone()
        if not row:
            return None
        if row["session_expires_at"] <= now or row["disabled"]:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (th,))
            return None
    return _public(row)


def revoke_session(token: str | None) -> bool:
    if not token:
        return False
    with _db() as conn:
        cur = conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
    return cur.rowcount > 0


def revoke_all_sessions(user_id: str) -> int:
    with _db() as conn:
        cur = conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    return cur.rowcount


def list_sessions(user_id: str, current_token: str | None = None) -> list[dict]:
    """当前用户未过期会话（设备列表）。只返回公开 sid，不返回 token 或摘要。"""
    now = time.time()
    cur_hash = _token_hash(current_token) if current_token else ""
    with _db() as conn:
        rows = conn.execute(
            "SELECT sid, created_at, expires_at, user_agent, token_hash FROM sessions "
            "WHERE user_id = ? AND expires_at > ? ORDER BY created_at DESC",
            (user_id, now),
        ).fetchall()
    out = []
    for r in rows:
        ua = r["user_agent"] or ""
        out.append({
            "id": r["sid"],
            "user_agent": ua,
            "device": describe_device(ua),
            "created_at": r["created_at"],
            "expires_at": r["expires_at"],
            "current": bool(cur_hash) and hmac.compare_digest(r["token_hash"], cur_hash),
        })
    return out


def describe_device(ua: str) -> str:
    """把 User-Agent 粗略归成人类可读的设备名（只用于展示，不做指纹）。"""
    ua = ua or ""
    browser = "浏览器"
    for key, name in (("Edg/", "Edge"), ("Chrome/", "Chrome"), ("Firefox/", "Firefox"),
                      ("Safari/", "Safari"), ("curl/", "curl"), ("Python", "Python 客户端")):
        if key in ua:
            browser = name
            break
    system = "未知系统"
    for key, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                      ("Mac OS X", "macOS"), ("Macintosh", "macOS"), ("Windows", "Windows"),
                      ("Linux", "Linux")):
        if key in ua:
            system = name
            break
    return f"{browser} · {system}" if ua else "未知设备"


def revoke_session_by_sid(user_id: str, sid: str) -> bool:
    """吊销当前用户名下的某个会话（不能吊销别人的）。"""
    if not sid:
        return False
    with _db() as conn:
        cur = conn.execute("DELETE FROM sessions WHERE user_id = ? AND sid = ?", (user_id, sid))
    return cur.rowcount > 0


def revoke_other_sessions(user_id: str, current_token: str | None) -> int:
    """吊销当前用户除当前会话外的全部设备。"""
    with _db() as conn:
        if current_token:
            cur = conn.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                               (user_id, _token_hash(current_token)))
        else:
            cur = conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    return cur.rowcount


def _password_row(user_id: str) -> sqlite3.Row | None:
    with _db() as conn:
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def change_password(user_id: str, old_password: str, new_password: str,
                    current_token: str | None = None) -> dict:
    """用户改密：校验旧密码 → 写新哈希 → 吊销其他设备，保留当前会话。"""
    row = _password_row(user_id)
    if not row:
        raise AuthError("用户不存在", 404, "user_not_found")
    if not _verify_password(old_password or "", row["password_hash"]):
        raise AuthError("当前密码不正确", 400, "bad_old_password")
    p = validate_password(new_password)
    if _verify_password(p, row["password_hash"]):
        raise AuthError("新密码不能与当前密码相同", 400, "same_password")
    with _db() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (_hash_password(p), user_id))
    revoked = revoke_other_sessions(user_id, current_token)
    return {"ok": True, "revoked_others": revoked}


def reset_password(user_id: str, new_password: str) -> dict:
    """管理员重置密码：写入新哈希并吊销该用户全部会话。"""
    row = _password_row(user_id)
    if not row:
        raise AuthError("用户不存在", 404, "user_not_found")
    p = validate_password(new_password)
    with _db() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (_hash_password(p), user_id))
    revoked = revoke_all_sessions(user_id)
    return {"ok": True, "revoked_sessions": revoked}


# ---------------- 用户管理（管理员） ----------------

def _admin_count(conn: sqlite3.Connection, exclude: str | None = None) -> int:
    if exclude:
        return conn.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin' AND disabled = 0 AND id != ?",
                            (exclude,)).fetchone()["c"]
    return conn.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin' AND disabled = 0").fetchone()["c"]


def list_users() -> list[dict]:
    """管理员视角的用户列表：含角色、状态、创建/最后登录时间、活跃会话数。"""
    now = time.time()
    with _db() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
        counts = {r["user_id"]: r["c"] for r in conn.execute(
            "SELECT user_id, COUNT(*) AS c FROM sessions WHERE expires_at > ? GROUP BY user_id", (now,))}
    out = []
    for r in rows:
        u = _public(r)
        u["active_sessions"] = int(counts.get(r["id"], 0))
        out.append(u)
    return out


def set_role(user_id: str, role: str) -> dict:
    """改角色；禁止把最后一个可用管理员降级为 sales。"""
    if role not in ROLES:
        raise AuthError("角色只能是 admin 或 sales", 400, "invalid_role")
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise AuthError("用户不存在", 404, "user_not_found")
        if row["role"] == "admin" and role != "admin" and not row["disabled"]:
            if _admin_count(conn, exclude=user_id) == 0:
                raise AuthError("不能降级最后一个管理员，请先指定另一位管理员", 409, "last_admin")
        conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
    return get_user(user_id)


def set_status(user_id: str, enabled: bool) -> dict:
    """启用/禁用账号。禁用立即吊销全部会话；禁止禁用最后一个可用管理员。"""
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise AuthError("用户不存在", 404, "user_not_found")
        if not enabled and row["role"] == "admin" and not row["disabled"]:
            if _admin_count(conn, exclude=user_id) == 0:
                raise AuthError("不能禁用最后一个管理员，请先指定另一位管理员", 409, "last_admin")
        conn.execute("UPDATE users SET disabled = ? WHERE id = ?", (0 if enabled else 1, user_id))
    revoked = revoke_all_sessions(user_id) if not enabled else 0
    return {**get_user(user_id), "revoked_sessions": revoked}


# ---------------- 审计日志 ----------------

def log_audit(actor: dict | None, action: str, target: str = "", detail="", ip: str = "") -> None:
    """写一条敏感操作审计日志。detail 可为 str 或 dict（JSON 序列化）；绝不记录密码/Token。"""
    actor = actor or {}
    if not isinstance(detail, str):
        detail = json.dumps(detail or {}, ensure_ascii=False)
    try:
        with _db() as conn:
            conn.execute(
                "INSERT INTO audit_logs (actor_id, actor_name, action, target, detail, ip, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (actor.get("id", ""), actor.get("username", ""), action, str(target or ""),
                 detail[:2000], str(ip or ""), time.time()),
            )
    except Exception as e:  # noqa: BLE001  审计失败不应让业务 500，但要留痕到服务日志
        print(f"[audit] 写入失败 action={action}: {e}")


def list_audit(limit: int = 100, offset: int = 0, action: str = "") -> dict:
    limit = max(1, min(int(limit or 100), 500))
    offset = max(0, int(offset or 0))
    with _db() as conn:
        if action:
            total = conn.execute("SELECT COUNT(*) AS c FROM audit_logs WHERE action LIKE ?",
                                 (action + "%",)).fetchone()["c"]
            rows = conn.execute(
                "SELECT * FROM audit_logs WHERE action LIKE ? ORDER BY id DESC LIMIT ? OFFSET ?",
                (action + "%", limit, offset)).fetchall()
        else:
            total = conn.execute("SELECT COUNT(*) AS c FROM audit_logs").fetchone()["c"]
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ? OFFSET ?",
                                (limit, offset)).fetchall()
    return {"total": int(total), "items": [dict(r) for r in rows]}


# ---------------- 注册限流 ----------------

class RegisterLimiter:
    """按 IP 的滑动窗口注册限流（默认 10 次/小时），进程内计数，超限返回 Retry-After。"""

    def __init__(self, window: float = 3600.0, max_attempts: int = 10):
        self.window = window
        self.max_attempts = max_attempts
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def retry_after(self, ip: str, now: float | None = None) -> int:
        now = time.time() if now is None else now
        with self._lock:
            arr = [t for t in self._hits.get(ip, []) if now - t < self.window]
            if arr:
                self._hits[ip] = arr
            else:
                self._hits.pop(ip, None)
            if len(arr) < self.max_attempts:
                return 0
            return max(1, int(self.window - (now - arr[0])))

    def hit(self, ip: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            if len(self._hits) > 5000:      # 防御性清理
                cutoff = now - self.window
                self._hits = {k: [t for t in v if t >= cutoff] for k, v in self._hits.items()}
                self._hits = {k: v for k, v in self._hits.items() if v}
            self._hits.setdefault(ip, []).append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


REGISTER_LIMITER = RegisterLimiter(window=float(config.REGISTER_RATE_WINDOW),
                                   max_attempts=int(config.REGISTER_RATE_LIMIT))


# ---------------- 登录失败节流 ----------------

class LoginThrottle:
    """进程内滑动窗口节流：同一 IP+用户名失败 8 次 / 5 分钟，或同一 IP 失败 40 次 / 5 分钟。"""

    def __init__(self, window: float = 300.0, max_user: int = 8, max_ip: int = 40):
        self.window = window
        self.max_user = max_user
        self.max_ip = max_ip
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _user_key(ip: str, username: str) -> str:
        return f"u|{ip}|{(username or '').strip().lower()}"

    @staticmethod
    def _ip_key(ip: str) -> str:
        return f"i|{ip}"

    def _prune(self, key: str, now: float) -> list[float]:
        arr = [t for t in self._fails.get(key, []) if now - t < self.window]
        if arr:
            self._fails[key] = arr
        else:
            self._fails.pop(key, None)
        return arr

    def retry_after(self, ip: str, username: str) -> int:
        """返回还需等待的秒数；0 表示未被限制。"""
        now = time.time()
        uk, ik = self._user_key(ip, username), self._ip_key(ip)
        with self._lock:
            u = self._prune(uk, now)
            i = self._prune(ik, now)
            if len(u) < self.max_user and len(i) < self.max_ip:
                return 0
            latest = max([t for t in (u + i)] or [now])
            return max(1, int(self.window - (now - latest)))

    def fail(self, ip: str, username: str) -> None:
        now = time.time()
        with self._lock:
            if len(self._fails) > 5000:      # 防御性清理，避免长期运行内存无限增长
                cutoff = now - self.window
                self._fails = {k: [t for t in v if t >= cutoff] for k, v in self._fails.items()}
                self._fails = {k: v for k, v in self._fails.items() if v}
            self._fails.setdefault(self._user_key(ip, username), []).append(now)
            self._fails.setdefault(self._ip_key(ip), []).append(now)

    def success(self, ip: str, username: str) -> None:
        with self._lock:
            self._fails.pop(self._user_key(ip, username), None)


THROTTLE = LoginThrottle()
