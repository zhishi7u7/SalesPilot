"""账号体系与多用户隔离单元测试（不依赖 LLM / 网络）。

运行：./.venv/bin/python -m unittest tests.test_auth -v
覆盖：注册校验、密码哈希、登录、会话签发/过期/吊销、登录节流、
      会话与 Trace 按账号隔离、升级前遗留数据认领。
"""
from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from app import auth, config, store, trace


class AuthTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self._old_auth = config.AUTH_DB
        config.AUTH_DB = str(Path(self._td.name) / "auth.db")
        auth.init_db()

    def tearDown(self):
        config.AUTH_DB = self._old_auth
        self._td.cleanup()

    def test_register_login_and_validation(self):
        for bad in ("", "有 空格", "x" * 33, "___", "a a"):
            with self.assertRaises(auth.AuthError, msg=f"username={bad!r}") as cm:
                auth.register(bad, "abc12345")
            self.assertEqual(cm.exception.status, 400)

        for bad in ("12345", "a" * 73, "      "):
            with self.assertRaises(auth.AuthError, msg=f"password={bad!r}") as cm:
                auth.register("valid_user", bad)
            self.assertEqual(cm.exception.code, "invalid_password")

        u = auth.register("Alice", "abc12345", "  爱丽丝  ")
        self.assertEqual(u["username"], "Alice")
        self.assertEqual(u["display_name"], "爱丽丝")
        self.assertTrue(u["id"].startswith("u_"))

        # 用户名不区分大小写唯一
        with self.assertRaises(auth.AuthError) as cm:
            auth.register("alice", "xyz12345")
        self.assertEqual(cm.exception.status, 409)

        # 密码只存 scrypt 哈希，绝不落明文
        with sqlite3.connect(config.AUTH_DB) as conn:
            ph = conn.execute("SELECT password_hash FROM users WHERE id = ?", (u["id"],)).fetchone()[0]
        self.assertTrue(ph.startswith("scrypt$"))
        self.assertNotIn("abc12345", ph)

        self.assertIsNone(auth.authenticate("alice", "wrong123"))
        self.assertIsNone(auth.authenticate("nobody", "abc12345"))
        got = auth.authenticate("ALICE", "abc12345")
        self.assertIsNotNone(got)
        self.assertEqual(got["id"], u["id"])
        self.assertIsNotNone(got["last_login_at"])

        # 放宽后的规则：支持邮箱/手机号/中文用户名，密码只要求 6-72 位（不强制字符组合）
        for uname, pwd in (("13800138000", "123456"), ("sales@example.com", "abcdef"),
                           ("销售小王", "12345678")):
            ok_user = auth.register(uname, pwd)
            self.assertEqual(ok_user["username"], uname)
            self.assertIsNotNone(auth.authenticate(uname, pwd))

    def test_session_lifecycle(self):
        u = auth.register("bob", "abc12345")
        s = auth.create_session(u["id"], "unit-test")
        self.assertTrue(len(s["token"]) > 30)
        self.assertEqual(auth.get_user_by_token(s["token"])["id"], u["id"])
        self.assertIsNone(auth.get_user_by_token("not-a-token"))
        self.assertIsNone(auth.get_user_by_token(""))

        # 库里只存 Token 摘要，不存明文
        with sqlite3.connect(config.AUTH_DB) as conn:
            stored = conn.execute("SELECT token_hash FROM sessions").fetchone()[0]
        self.assertNotEqual(stored, s["token"])
        self.assertEqual(len(stored), 64)

        self.assertTrue(auth.revoke_session(s["token"]))
        self.assertIsNone(auth.get_user_by_token(s["token"]))

        # 过期会话失效并被清理
        s2 = auth.create_session(u["id"])
        with sqlite3.connect(config.AUTH_DB) as conn:
            conn.execute("UPDATE sessions SET expires_at = ? WHERE token_hash != ?",
                         (time.time() - 1, "x"))
            conn.commit()
        self.assertIsNone(auth.get_user_by_token(s2["token"]))
        with sqlite3.connect(config.AUTH_DB) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)

        # 全量吊销（改密/封禁时使用）
        t1 = auth.create_session(u["id"])["token"]
        t2 = auth.create_session(u["id"])["token"]
        self.assertEqual(auth.revoke_all_sessions(u["id"]), 2)
        self.assertIsNone(auth.get_user_by_token(t1))
        self.assertIsNone(auth.get_user_by_token(t2))

    def test_login_throttle(self):
        th = auth.LoginThrottle(window=300, max_user=3, max_ip=5)
        ip, name = "1.2.3.4", "alice"
        self.assertEqual(th.retry_after(ip, name), 0)
        for _ in range(3):
            th.fail(ip, name)
        self.assertGreater(th.retry_after(ip, name), 0)
        # 另一个用户名不受影响
        self.assertEqual(th.retry_after(ip, "bob"), 0)
        # 登录成功清掉该用户名的失败计数
        th.success(ip, name)
        self.assertEqual(th.retry_after(ip, name), 0)
        # 同 IP 失败总量限制
        for i in range(5):
            th.fail(ip, f"user{i}")
        self.assertGreater(th.retry_after(ip, "fresh"), 0)


class IsolationTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self._old_conv = config.CONVERSATION_DB
        self._old_trace = config.TRACE_DB
        self._old_store_path = store.DB_PATH
        store.DB_PATH = Path(self._td.name) / "conversations.db"
        config.TRACE_DB = str(Path(self._td.name) / "traces.db")
        store.init_db()
        trace.init_db()

    def tearDown(self):
        store.DB_PATH = self._old_store_path
        config.CONVERSATION_DB = self._old_conv
        config.TRACE_DB = self._old_trace
        self._td.cleanup()

    def test_conversation_owner_isolation(self):
        c1 = store.create_conversation("u1 的会话", user_id="u1")
        c2 = store.create_conversation("u2 的会话", user_id="u2")
        self.assertEqual([c["id"] for c in store.list_conversations(user_id="u1")], [c1["id"]])
        self.assertEqual([c["id"] for c in store.list_conversations(user_id="u2")], [c2["id"]])
        self.assertEqual(len(store.list_conversations()), 2)      # 不传 user_id 保持旧行为

        self.assertIsNotNone(store.get_conversation(c1["id"], user_id="u1"))
        self.assertIsNone(store.get_conversation(c1["id"], user_id="u2"))
        self.assertFalse(store.rename_conversation(c1["id"], "被越权改名", user_id="u2"))
        self.assertEqual(store.get_conversation(c1["id"], user_id="u1")["title"], "u1 的会话")
        self.assertFalse(store.delete_conversation(c1["id"], user_id="u2"))
        self.assertIsNotNone(store.get_conversation(c1["id"], user_id="u1"))

        store.add_message(c1["id"], "user", "你好")
        self.assertTrue(store.delete_conversation(c1["id"], user_id="u1"))
        self.assertEqual(store.list_messages(c1["id"]), [])       # 消息级联删除

    def test_claim_orphan_conversations(self):
        legacy = store.create_conversation("升级前的会话")          # user_id 为空串
        owned = store.create_conversation("已有归属", user_id="u2")
        self.assertEqual(store.list_conversations(user_id="u1"), [])
        self.assertEqual(store.claim_orphan_conversations("u1"), 1)
        ids_u1 = [c["id"] for c in store.list_conversations(user_id="u1")]
        ids_u2 = [c["id"] for c in store.list_conversations(user_id="u2")]
        self.assertEqual(ids_u1, [legacy["id"]])
        self.assertEqual(ids_u2, [owned["id"]])

    def test_trace_owner_isolation(self):
        t1 = trace.Tracer(conversation_id="c1", query="u1 的问题", user_id="u1")
        t1.intent = "product_qa"
        with t1.span("router") as d:
            d["intent"] = "product_qa"
        t1.finalize()
        t2 = trace.Tracer(conversation_id="c2", query="u2 的问题", user_id="u2")
        t2.finalize()

        self.assertIsNotNone(trace.get_trace(t1.request_id, user_id="u1"))
        self.assertIsNone(trace.get_trace(t1.request_id, user_id="u2"))
        self.assertEqual([t["request_id"] for t in trace.list_traces(user_id="u1")], [t1.request_id])
        self.assertEqual(len(trace.list_traces(user_id="u2")), 1)
        self.assertEqual(trace.summary(user_id="u1")["count"], 1)
        self.assertEqual(trace.summary(user_id="u2")["count"], 1)
        self.assertEqual(trace.summary(user_id="u1")["avg_spans"], 1)
        self.assertEqual(trace.summary(user_id="nobody")["count"], 0)

        # 升级前未归属的轨迹由首个账号认领
        legacy = trace.Tracer(conversation_id="c0", query="升级前")
        legacy.finalize()
        self.assertEqual(trace.summary(user_id="u1")["count"], 1)
        self.assertEqual(trace.claim_orphan_traces("u1"), 1)
        self.assertEqual(trace.summary(user_id="u1")["count"], 2)
        self.assertEqual(trace.summary(user_id="u2")["count"], 1)


if __name__ == "__main__":
    unittest.main()
