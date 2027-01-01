"""临时实例接口集成测试（真实 HTTP + 临时 DATA_DIR + 临时端口，不触碰真实数据）。

运行：./.venv/bin/python -m unittest tests.test_integration -v
覆盖：角色权限 403/200、资料敏感操作收口、上传人记录、审计日志、
      禁用后旧 Cookie 401、改密/重置密码吊销会话、注册限流 429 + Retry-After。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TempInstanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory(prefix="sp_it_")
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env.update({
            "DATA_DIR": cls._td.name, "PORT": str(cls.port), "HOST": "127.0.0.1",
            "AUTH_ENABLED": "1", "EMBED_PROVIDER": "none", "GUARD_LLM_VERIFY": "0",
            "PROFILE_ENABLED": "0", "REGISTER_RATE_LIMIT": "3", "REGISTER_RATE_WINDOW": "3600",
            "PYTHONUNBUFFERED": "1",
        })
        cls.log = open(Path(cls._td.name) / "server.log", "w")
        cls.proc = subprocess.Popen([sys.executable, "server.py"], cwd=str(ROOT), env=env,
                                    stdout=cls.log, stderr=subprocess.STDOUT)
        for _ in range(120):
            try:
                if requests.get(cls.base + "/api/health", timeout=1).status_code == 200:
                    break
            except Exception:  # noqa: BLE001
                pass
            if cls.proc.poll() is not None:
                raise RuntimeError("临时服务启动失败:\n" + (Path(cls._td.name) / "server.log").read_text()[-2000:])
            time.sleep(0.25)
        else:
            raise RuntimeError("临时服务启动超时")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.log.close()
        cls._td.cleanup()

    def _reg(self, username, password="abc12345", display=None):
        s = requests.Session()
        r = s.post(self.base + "/api/auth/register",
                   json={"username": username, "password": password, "display_name": display or username})
        return s, r

    def _login(self, username, password="abc12345"):
        s = requests.Session()
        r = s.post(self.base + "/api/auth/login", json={"username": username, "password": password})
        return s, r

    def test_full_rbac_flow(self):
        # ---- 注册：首个 admin，其余 sales；第 4 次触发 IP 限流 ----
        admin, r = self._reg("admin_it", display="管理员")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["user"]["role"], "admin")
        sales, r = self._reg("sales_it", display="销售")
        self.assertEqual(r.json()["user"]["role"], "sales")
        sales_id = r.json()["user"]["id"]
        admin_id = admin.json() if False else admin.get(self.base + "/api/auth/me").json()["user"]["id"]
        third, r = self._reg("third_it")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["role"], "sales")
        limited, r = self._reg("fourth_it")
        self.assertEqual(r.status_code, 429)
        self.assertGreater(int(r.headers.get("Retry-After", "0")), 0)

        # ---- me 返回 role ----
        me = sales.get(self.base + "/api/auth/me").json()["user"]
        self.assertEqual(me["role"], "sales")
        self.assertEqual(me["display_name"], "销售")

        # ---- 管理接口：销售全部 403，管理员 200 ----
        for method, path, body in [
            ("get", "/api/admin/users", None),
            ("patch", f"/api/admin/users/{sales_id}/role", {"role": "admin"}),
            ("post", f"/api/admin/users/{sales_id}/reset-password", {"new_password": "hack12345"}),
            ("post", f"/api/admin/users/{sales_id}/status", {"enabled": False}),
            ("get", "/api/admin/audit", None),
        ]:
            rr = getattr(sales, method)(self.base + path, json=body) if body is not None else getattr(sales, method)(self.base + path)
            self.assertEqual(rr.status_code, 403, f"{method} {path} -> {rr.status_code} {rr.text}")
            self.assertEqual(rr.json()["code"], "forbidden")
        rr = admin.get(self.base + "/api/admin/users")
        self.assertEqual(rr.status_code, 200)
        roles = {u["username"]: u["role"] for u in rr.json()["users"]}
        self.assertEqual(roles, {"admin_it": "admin", "sales_it": "sales", "third_it": "sales"})

        # ---- 资料库：销售可查看/上传，不能删/改名/切归属/重入库/清空/重建 ----
        content = "测试资料\n\n这款演示车的纯电续航为 188 公里。\n".encode("utf-8")
        rr = sales.post(self.base + "/api/upload?filename=integration.md&scope=persist", data=content)
        self.assertEqual(rr.status_code, 200, rr.text)
        doc = rr.json()
        doc_id = doc["doc_id"]
        self.assertEqual(doc["uploaded_by"], sales_id)
        self.assertEqual(doc["uploaded_by_name"], "sales_it")
        self.assertEqual(sales.get(self.base + "/api/uploads").status_code, 200)

        for method, path, kwargs in [
            ("patch", f"/api/uploads/{doc_id}", {"json": {"name": "越权改名"}}),
            ("patch", f"/api/uploads/{doc_id}", {"json": {"scope": "temp"}}),
            ("post", f"/api/uploads/{doc_id}/reindex", {}),
            ("delete", f"/api/uploads/{doc_id}", {}),
            ("delete", "/api/uploads", {"params": {"scope": "temp"}}),
            ("post", "/api/rebuild", {}),
        ]:
            rr = getattr(sales, method)(self.base + path, **kwargs)
            self.assertEqual(rr.status_code, 403, f"{method} {path} -> {rr.status_code}")
        # 销售越权删除失败后资料仍在
        self.assertEqual(len(sales.get(self.base + "/api/uploads").json()["uploads"]), 1)

        # 管理员：改名 / 切归属 / 重新入库 / 重建索引 / 删除
        rr = admin.patch(self.base + f"/api/uploads/{doc_id}", json={"name": "集成测试资料.md"})
        self.assertEqual(rr.status_code, 200, rr.text)
        rr = admin.patch(self.base + f"/api/uploads/{doc_id}", json={"scope": "temp"})
        self.assertEqual(rr.json()["scope"], "temp")
        rr = admin.post(self.base + f"/api/uploads/{doc_id}/reindex")
        self.assertEqual(rr.status_code, 200, rr.text)
        self.assertEqual(rr.json()["uploaded_by_name"], "sales_it")   # 重新入库保留上传人
        rr = admin.post(self.base + "/api/rebuild")
        self.assertEqual(rr.status_code, 200, rr.text)
        self.assertTrue(rr.json()["ok"])
        rr = admin.delete(self.base + f"/api/uploads/{doc_id}")
        self.assertEqual(rr.status_code, 200)

        # ---- 审计日志 ----
        rr = admin.get(self.base + "/api/admin/audit")
        self.assertEqual(rr.status_code, 200)
        actions = [x["action"] for x in rr.json()["items"]]
        for a in ("doc.rename", "doc.scope", "doc.reindex", "kb.rebuild", "doc.delete"):
            self.assertIn(a, actions)
        self.assertTrue(all(x["actor_name"] == "admin_it" and x["ip"] for x in rr.json()["items"]))
        self.assertEqual(sales.get(self.base + "/api/admin/audit").status_code, 403)

        # ---- 角色：禁止降级最后管理员；提升后可以降级 ----
        rr = admin.patch(self.base + f"/api/admin/users/{admin_id}/role", json={"role": "sales"})
        self.assertEqual(rr.status_code, 409)
        self.assertEqual(rr.json()["code"], "last_admin")
        rr = admin.patch(self.base + f"/api/admin/users/{sales_id}/role", json={"role": "admin"})
        self.assertEqual(rr.status_code, 200)
        self.assertEqual(rr.json()["user"]["role"], "admin")
        rr = admin.patch(self.base + f"/api/admin/users/{admin_id}/role", json={"role": "sales"})
        self.assertEqual(rr.status_code, 200)
        # 现在 sales_it 是最后一个管理员，admin_it 已降级 → 其管理接口立即 403
        self.assertEqual(admin.get(self.base + "/api/admin/users").status_code, 403)
        rr = sales.patch(self.base + f"/api/admin/users/{sales_id}/role", json={"role": "sales"})
        self.assertEqual(rr.status_code, 409)

        # ---- 会话与改密（用 third_it 做普通用户，避免影响上面的管理员链） ----
        dev1 = third
        dev2, _ = self._login("third_it")
        dev3, _ = self._login("third_it")
        lst = dev1.get(self.base + "/api/auth/sessions").json()["sessions"]
        self.assertEqual(len(lst), 3)
        self.assertEqual(sum(1 for x in lst if x["current"]), 1)
        others = [x for x in lst if not x["current"]]
        # 吊销单个设备
        rr = dev1.delete(self.base + f"/api/auth/sessions/{others[0]['id']}")
        self.assertEqual(rr.status_code, 200)
        self.assertEqual(dev1.get(self.base + "/api/conversations").status_code, 200)
        # 改密：旧密码错误 400；成功保留当前、吊销其他
        rr = dev1.post(self.base + "/api/auth/change-password",
                       json={"old_password": "wrongpass", "new_password": "newpass123"})
        self.assertEqual(rr.status_code, 400)
        self.assertEqual(rr.json()["code"], "bad_old_password")
        rr = dev1.post(self.base + "/api/auth/change-password",
                       json={"old_password": "abc12345", "new_password": "newpass123"})
        self.assertEqual(rr.status_code, 200, rr.text)
        self.assertEqual(dev1.get(self.base + "/api/conversations").status_code, 200)   # 当前保留
        self.assertEqual(dev2.get(self.base + "/api/conversations").status_code, 401)   # 另一设备失效
        self.assertEqual(dev3.get(self.base + "/api/conversations").status_code, 401)
        old_login, rr = self._login("third_it", "abc12345")
        self.assertEqual(rr.status_code, 401)
        new_login, rr = self._login("third_it", "newpass123")
        self.assertEqual(rr.status_code, 200)

        # ---- 禁用：旧 Cookie 立即 401、不能登录；启用后恢复 ----
        third_id = [u["id"] for u in sales.get(self.base + "/api/admin/users").json()["users"] if u["username"] == "third_it"][0]
        # 最后一个管理员（sales_id）不可禁用
        rr = sales.post(self.base + f"/api/admin/users/{sales_id}/status", json={"enabled": False})
        self.assertEqual(rr.status_code, 409)
        rr = sales.post(self.base + f"/api/admin/users/{third_id}/status", json={"enabled": False})
        self.assertEqual(rr.status_code, 200, rr.text)
        self.assertEqual(dev1.get(self.base + "/api/conversations").status_code, 401)
        self.assertEqual(new_login.get(self.base + "/api/conversations").status_code, 401)
        blocked, rr = self._login("third_it", "newpass123")
        self.assertEqual(rr.status_code, 403)
        self.assertEqual(rr.json()["code"], "account_disabled")
        rr = sales.post(self.base + f"/api/admin/users/{third_id}/status", json={"enabled": True})
        self.assertEqual(rr.status_code, 200)
        relog, rr = self._login("third_it", "newpass123")
        self.assertEqual(rr.status_code, 200)

        # ---- 管理员重置密码：吊销目标全部会话 ----
        rr = sales.post(self.base + f"/api/admin/users/{third_id}/reset-password",
                        json={"new_password": "reset99999"})
        self.assertEqual(rr.status_code, 200, rr.text)
        self.assertGreaterEqual(rr.json()["revoked_sessions"], 1)
        self.assertEqual(relog.get(self.base + "/api/conversations").status_code, 401)
        _, rr = self._login("third_it", "reset99999")
        self.assertEqual(rr.status_code, 200)
        # 审计不含任何明文密码
        audit = sales.get(self.base + "/api/admin/audit?limit=500").text
        for secret in ("newpass123", "reset99999", "abc12345"):
            self.assertNotIn(secret, audit)
        self.assertIn("admin.user.reset_password", audit)
        self.assertIn("admin.user.disable", audit)
        self.assertIn("auth.change_password", audit)

        # ---- 知识库缺口看板：仅管理员；返回 window / totals / gaps ----
        rr = sales.get(self.base + "/api/admin/gaps?limit=300")
        self.assertEqual(rr.status_code, 200, rr.text)
        body = rr.json()
        for key in ("window", "totals", "gaps"):
            self.assertIn(key, body)
        for key in ("requests", "no_evidence", "guardrail", "gap_queries"):
            self.assertIn(key, body["totals"])
        self.assertEqual(admin.get(self.base + "/api/admin/gaps").status_code, 403)   # 已降级为销售
        self.assertIn(requests.get(self.base + "/api/admin/gaps").status_code, (401, 403))

        # ---- PWA 资源：manifest / sw / 图标可访问，非法图标名 404 ----
        rr = requests.get(self.base + "/manifest.webmanifest")
        self.assertEqual(rr.status_code, 200)
        self.assertIn("SalesPilot", rr.text)
        rr = requests.get(self.base + "/sw.js")
        self.assertEqual(rr.status_code, 200)
        self.assertIn("fetch", rr.text)
        rr = requests.get(self.base + "/icons/icon-192.png")
        self.assertEqual(rr.status_code, 200)
        self.assertTrue(rr.content.startswith(b"\x89PNG"))
        self.assertEqual(requests.get(self.base + "/icons/nope.png").status_code, 404)

        # ---- 会话搜索：标题与消息内容都能命中，无匹配返回空 ----
        import sqlite3
        rr = sales.post(self.base + "/api/conversations", json={"title": "搜索测试_ES9_续航"})
        self.assertEqual(rr.status_code, 200, rr.text)
        cid = rr.json().get("id")
        self.assertTrue(cid)
        with sqlite3.connect(Path(self._td.name) / "conversations.db") as conn:
            conn.execute("INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?,?,?,?)",
                         (cid, "user", "客户最关心低温柔性 电池", time.time()))
        rr = sales.get(self.base + "/api/conversations", params={"q": "搜索测试"})
        self.assertEqual(rr.status_code, 200)
        self.assertTrue(any(c["id"] == cid for c in rr.json()["conversations"]), rr.text)
        rr = sales.get(self.base + "/api/conversations", params={"q": "低温柔性"})
        self.assertTrue(any(c["id"] == cid for c in rr.json()["conversations"]), "按消息内容搜索应命中")
        rr = sales.get(self.base + "/api/conversations", params={"q": "绝对不存在的关键词zzz"})
        self.assertEqual(rr.json()["conversations"], [])


if __name__ == "__main__":
    unittest.main()
