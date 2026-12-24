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
"""
from __future__ import annotations

import hashlib
import hmac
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

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id             TEXT PRIMARY KEY,
    username       TEXT NOT NULL,
    username_lower TEXT NOT NULL UNIQUE,
    display_name   TEXT NOT NULL DEFAULT '',
    password_hash  TEXT NOT NULL,
    created_at     REAL NOT NULL,
    last_login_at  REAL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    user_agent TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_exp  ON sessions(expires_at);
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


def init_db() -> None:
    """建表（幂等）+ 清理过期会话。"""
    with _db() as conn:
        conn.executescript(_SCHEMA)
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
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"] or row["username"],
        "created_at": row["created_at"],
        "last_login_at": row["last_login_at"] if "last_login_at" in row.keys() else None,
    }


def local_user() -> dict:
    """AUTH_ENABLED=0 时使用的单用户身份（兼容本地离线/评测）。"""
    return {"id": "local", "username": "local", "display_name": "本地用户",
            "created_at": 0.0, "last_login_at": None}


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
            conn.execute(
                "INSERT INTO users (id, username, username_lower, display_name, password_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (uid, u, u.lower(), d, _hash_password(p), now),
            )
    except sqlite3.IntegrityError:
        raise AuthError("用户名已被注册，换一个试试", 409, "username_taken")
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
    now = time.time()
    with _db() as conn:
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, row["id"]))
    return get_user(row["id"])


# ---------------- 会话 ----------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(user_id: str, user_agent: str = "") -> dict:
    """签发新的会话 Token；返回明文 token（只交给 Set-Cookie）与过期时间。"""
    token = secrets.token_urlsafe(32)
    now = time.time()
    expires_at = now + config.AUTH_SESSION_DAYS * 86400
    with _db() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at, user_agent) "
            "VALUES (?, ?, ?, ?, ?)",
            (_token_hash(token), user_id, now, expires_at, (user_agent or "")[:240]),
        )
    return {"token": token, "expires_at": expires_at}


def get_user_by_token(token: str | None) -> dict | None:
    """按 Cookie Token 取当前用户；不存在 / 过期返回 None。"""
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
        if row["session_expires_at"] <= now:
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
