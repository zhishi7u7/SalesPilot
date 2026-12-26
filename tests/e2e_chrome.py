"""真实 Chrome E2E：管理员面板（用户/角色/重置密码/禁用/审计）+ 修改密码流程。

用临时 DATA_DIR + 临时端口启动实例，再用真实 Google Chrome（headless CDP）操作页面；
不触碰真实账号库。运行：./.venv/bin/python tests/e2e_chrome.py
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
import websocket

ROOT = Path(__file__).resolve().parent.parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CDP:
    def __init__(self, ws_url: str):
        self.ws = websocket.create_connection(ws_url, timeout=40, suppress_origin=True)
        self._id = 0

    def call(self, method: str, params: dict | None = None, dialog_prompt: str | None = None) -> dict:
        self._id += 1
        rid = self._id
        self.ws.send(json.dumps({"id": rid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == rid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result", {})
            if msg.get("method") == "Page.javascriptDialogOpening":
                ev = msg["params"]
                self._id += 1
                text = dialog_prompt if ev.get("type") == "prompt" else ""
                self.ws.send(json.dumps({"id": self._id, "method": "Page.handleJavaScriptDialog",
                                         "params": {"accept": True, "promptText": text or ""}}))

    def eval(self, expr: str, dialog_prompt: str | None = None):
        res = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True},
                        dialog_prompt=dialog_prompt)
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def wait(self, expr: str, timeout: float = 20.0, label: str = ""):
        end = time.time() + timeout
        last = None
        while time.time() < end:
            try:
                last = self.eval(f"Boolean({expr})")
                if last:
                    return True
            except Exception as e:  # noqa: BLE001
                last = str(e)
            time.sleep(0.15)
        raise AssertionError(f"等待超时: {label or expr} (last={last})")


def set_val(cdp: CDP, sel: str, val: str):
    cdp.eval(f"""(() => {{ const el = document.querySelector({json.dumps(sel)}); if (!el) throw new Error('missing {sel}');
      el.value = {json.dumps(val)}; el.dispatchEvent(new Event('input', {{bubbles:true}})); return true; }})()""")


def click(cdp: CDP, sel: str, dialog_prompt: str | None = None):
    cdp.eval(f"""(() => {{ const el = document.querySelector({json.dumps(sel)}); if (!el) throw new Error('missing {sel}');
      el.click(); return true; }})()""", dialog_prompt=dialog_prompt)


def main():
    td = tempfile.mkdtemp(prefix="sp_e2e_")
    port = free_port()
    debug_port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env.update({"DATA_DIR": td, "PORT": str(port), "HOST": "127.0.0.1", "AUTH_ENABLED": "1",
                "EMBED_PROVIDER": "none", "GUARD_LLM_VERIFY": "0", "PROFILE_ENABLED": "0",
                "REGISTER_RATE_LIMIT": "50", "PYTHONUNBUFFERED": "1"})
    log = open(Path(td) / "server.log", "w")
    server = subprocess.Popen([sys.executable, "server.py"], cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
    chrome = None
    checks = []

    def ok(name, cond, extra=""):
        checks.append((name, bool(cond)))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}{'  → ' + extra if extra else ''}")
        if not cond:
            raise AssertionError(name)

    try:
        for _ in range(120):
            try:
                if requests.get(base + "/api/health", timeout=1).status_code == 200:
                    break
            except Exception:  # noqa: BLE001
                pass
            if server.poll() is not None:
                raise RuntimeError("临时服务启动失败: " + (Path(td) / "server.log").read_text()[-2000:])
            time.sleep(0.25)
        else:
            raise RuntimeError("临时服务启动超时")

        profile_dir = Path(td) / "chrome-profile"
        chrome = subprocess.Popen([
            CHROME, "--headless=new", f"--remote-debugging-port={debug_port}", "--remote-allow-origins=*",
            f"--user-data-dir={profile_dir}", "--no-first-run", "--no-default-browser-check", "--disable-gpu",
            "--window-size=1440,1000", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ws_url = None
        for _ in range(120):
            try:
                targets = requests.get(f"http://127.0.0.1:{debug_port}/json/list", timeout=1).json()
                pages = [t for t in targets if t.get("type") == "page"]
                if pages:
                    ws_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        if not ws_url:
            raise RuntimeError("Chrome 调试端口未就绪")
        cdp = CDP(ws_url)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Page.navigate", {"url": base + "/"})
        cdp.wait("document.readyState === 'complete' && document.querySelector('#authView') && !document.querySelector('#authView').hidden", label="登录页")
        ok("Chrome 打开登录页", True)

        # ---- 页面注册管理员 ----
        click(cdp, "#tabRegister")
        cdp.wait("document.querySelector('#fieldDisplay') && !document.querySelector('#fieldDisplay').hidden", label="注册表单")
        set_val(cdp, "#authUsername", "admin_e2e")
        set_val(cdp, "#authPassword", "admin12345")
        set_val(cdp, "#authConfirm", "admin12345")
        set_val(cdp, "#authDisplay", "管理员E2E")
        click(cdp, "#authSubmit")
        cdp.wait("!document.querySelector('#app').hidden && !document.querySelector('#userBox').hidden && !document.querySelector('#btnAdmin').hidden", label="管理员进入工作区")
        ok("页面注册首个用户并自动成为管理员", True)
        ok("管理员入口可见且显示管理员标识", "管理员" in cdp.eval("document.querySelector('#suId').textContent"))

        # 管理员已存在：再通过接口注册第二个账号，自动为普通销售
        r = requests.post(base + "/api/auth/register", json={"username": "sales_e2e", "password": "sales12345", "display_name": "销售E2E"})
        ok("第二个注册用户自动为 sales", r.status_code == 200 and r.json()["user"]["role"] == "sales", r.text[:120])

        # ---- 账号安全：修改密码 ----
        click(cdp, "#btnSecurity")
        cdp.wait("!document.querySelector('#securityModal').hidden && document.querySelectorAll('#sessList .sess-item').length >= 1", label="账号安全弹窗")
        ok("登录设备列表显示当前设备", cdp.eval("document.querySelectorAll('#sessList .sess-cur').length") == 1)
        set_val(cdp, "#oldPwd", "admin12345")
        set_val(cdp, "#newPwd", "admin99999")
        set_val(cdp, "#confirmPwd", "admin99999")
        click(cdp, "#pwdSubmit")
        cdp.wait("document.querySelector('#secMsg').textContent.includes('密码已更新')", label="改密成功提示")
        ok("页面改密成功且当前会话保持登录", cdp.eval("!document.querySelector('#app').hidden && document.querySelector('#secMsg').classList.contains('ok')"))
        click(cdp, "#secClose")

        # ---- 管理员面板 ----
        click(cdp, "#btnAdmin")
        cdp.wait("!document.querySelector('#adminModal').hidden && document.querySelectorAll('#adminUsersBody tr').length >= 2", label="管理面板用户列表")
        ok("管理面板加载 2 个用户", cdp.eval("document.querySelectorAll('#adminUsersBody tr').length") == 2)
        sales_row = "[...document.querySelectorAll('#adminUsersBody tr')].find(r => r.textContent.includes('sales_e2e'))"
        ok("普通销售初始角色为 sales", cdp.eval(f"({sales_row}).querySelector('.role-select').value") == "sales")

        # 角色切换 sales → admin
        cdp.eval(f"""(() => {{ const sel = ({sales_row}).querySelector('.role-select'); sel.value = 'admin'; sel.dispatchEvent(new Event('change', {{bubbles:true}})); return true; }})()""")
        cdp.wait(f"({sales_row}) && ({sales_row}).querySelector('.role-select').value === 'admin'", label="角色提升为 admin")
        cdp.wait("document.querySelector('#auditList').textContent.includes('admin.user.role')", label="审计出现角色变更")
        ok("管理员页面切换角色并写入审计", True)

        # 重置密码（真实 JS prompt 对话框）
        cdp.eval(f"""(() => {{ ({sales_row}).querySelector('.act-reset').click(); return true; }})()""", dialog_prompt="reset12345")
        cdp.wait("document.querySelector('#auditList').textContent.includes('admin.user.reset_password')", label="审计出现重置密码")
        ok("管理员重置密码（prompt 对话框）并写审计", True)

        # 禁用用户（真实 confirm 对话框）
        cdp.eval(f"""(() => {{ ({sales_row}).querySelector('.act-status').click(); return true; }})()""")
        cdp.wait(f"({sales_row}).querySelector('.badge.disabled') !== null", label="用户显示已禁用")
        cdp.wait("document.querySelector('#auditList').textContent.includes('admin.user.disable')", label="审计出现禁用")
        ok("管理员禁用用户并写审计", True)

        # 截图（管理员面板）
        shot = cdp.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
        out_png = ROOT / "docs" / "screenshots" / "admin_panel.png"
        out_png.parent.mkdir(parents=True, exist_ok=True)
        out_png.write_bytes(base64.b64decode(shot["data"]))
        ok("管理员面板截图已保存", out_png.exists() and out_png.stat().st_size > 10000, str(out_png))

        # 被禁用账号：新密码也不能登录（接口验证）
        r = requests.post(base + "/api/auth/login", json={"username": "sales_e2e", "password": "reset12345"})
        ok("被禁用用户新密码登录返回 403 account_disabled", r.status_code == 403 and r.json().get("code") == "account_disabled", r.text[:120])

        # ---- 退出并用旧/新密码验证 ----
        click(cdp, "#adminClose")
        click(cdp, "#btnLogout")
        cdp.wait("!document.querySelector('#authView').hidden", label="退出回到登录页")
        set_val(cdp, "#authUsername", "admin_e2e")
        set_val(cdp, "#authPassword", "admin12345")
        click(cdp, "#authSubmit")
        cdp.wait("!document.querySelector('#authMsg').hidden && document.querySelector('#authMsg').textContent.includes('错误')", label="旧密码登录失败")
        ok("改密后旧密码无法登录", True)
        set_val(cdp, "#authPassword", "admin99999")
        click(cdp, "#authSubmit")
        cdp.wait("!document.querySelector('#app').hidden && !document.querySelector('#btnAdmin').hidden", label="新密码登录成功")
        ok("改密后新密码登录成功且管理入口可见", True)

        print(f"\nChrome E2E 全部通过：{len(checks)} 项")
    finally:
        try:
            if chrome is not None:
                chrome.terminate()
                try:
                    chrome.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    chrome.kill()
        except Exception:  # noqa: BLE001
            pass
        try:
            server.terminate()
            server.wait(timeout=8)
        except Exception:  # noqa: BLE001
            server.kill()
        log.close()
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    main()
