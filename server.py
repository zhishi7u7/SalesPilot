"""SalesPilot 服务端：FastAPI + SSE 流式输出 + 会话持久化 + 静态 Web 页面。

启动: python server.py  （默认 http://127.0.0.1:8000）

接口一览
--------
GET    /api/health                     服务与模型状态
POST   /api/auth/register              注册并自动登录（HttpOnly Cookie）
POST   /api/auth/login                 登录
POST   /api/auth/logout                退出登录（吊销当前会话）
GET    /api/auth/me                    当前登录用户（未登录返回 user: null）
POST   /api/chat                       SSE 流式问答（自动建会话、自动落库）
GET    /api/conversations              历史会话列表
POST   /api/conversations              新建空会话（前端也可不调用，首轮提问会自动建）
GET    /api/conversations/{cid}        会话详情 + 全部消息
PATCH  /api/conversations/{cid}        重命名会话
DELETE /api/conversations/{cid}        删除会话（级联删除消息）
POST   /api/rebuild                    重建知识库索引

资料管理
--------
POST   /api/upload                     上传资料（原始字节 + ?filename= & ?scope=，零 multipart 依赖）
GET    /api/uploads                    资料列表（?scope=temp|persist 只取某组）
GET    /api/uploads/{doc_id}           资料详情（元信息 + 解析全文 + 切块明细）
PATCH  /api/uploads/{doc_id}           改名 / 切换临时-长期归属
POST   /api/uploads/{doc_id}/reindex   用原始文件重新解析入库
DELETE /api/uploads/{doc_id}           删除单份（集合 + 文件一并清理）
DELETE /api/uploads                    清空资料（?scope= 只清某组）

资料分两组：temp（临时，服务启动时自动清除）与 persist（长期，重启后仍在）。

账号与隔离
----------
除 /api/health 与 /api/auth/* 外，所有 /api/* 都要求登录（Cookie: sp_session）。
会话、客户画像、Trace 轨迹按账号隔离；资料库为团队共享；内置知识库所有账号共用。
首个注册账号会接管升级前未归属的本地会话与轨迹。
"""
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from app import auth, config, docsets, store, trace
from app.agent import agent
from app.docparse import ParseError
from app.rag import build_index
from app.tools import profile as profile_tool

app = FastAPI(title="SalesPilot 智能销售助手")
WEB_DIR = Path(__file__).resolve().parent / "web"

store.init_db()
trace.init_db()
profile_tool.init_db()
auth.init_db()

# 临时资料的生命周期＝本次运行：启动时先清一次，避免上一轮遗留
docsets.purge_temp()


# ---------------- 请求体 ----------------

class ChatRequest(BaseModel):
    query: str
    reflection: bool = True
    conversation_id: str | None = None
    doc_id: str | None = None          # 指定后进入「资料问答模式」，只在该上传资料内检索


class ConversationCreate(BaseModel):
    title: str | None = None


class ConversationRename(BaseModel):
    title: str


class DocPatch(BaseModel):
    """资料局部更新：改名 / 切换临时-长期归属。两个字段都可选，但至少要给一个。"""
    name: str | None = None
    scope: str | None = None


class RegisterRequest(BaseModel):
    username: str
    password: str
    display_name: str | None = None


class LoginRequest(BaseModel):
    username: str
    password: str


# ---------------- 鉴权中间件 ----------------

# 无需登录即可访问的接口：健康检查 + 登录注册相关
PUBLIC_API = {"/api/health", "/api/auth/me", "/api/auth/register", "/api/auth/login", "/api/auth/logout"}


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """给每个 /api 请求解析当前用户；未登录访问受保护接口直接 401。

    AUTH_ENABLED=0 时不校验 Cookie，统一使用 local 单用户身份（兼容本地离线/评测）。
    """
    request.state.user = None
    path = request.url.path
    if path.startswith("/api/"):
        if not config.AUTH_ENABLED:
            request.state.user = auth.local_user()
        else:
            token = request.cookies.get(auth.COOKIE_NAME)
            user = auth.get_user_by_token(token) if token else None
            request.state.user = user
            if user is None and path not in PUBLIC_API:
                return JSONResponse({"ok": False, "error": "未登录或登录已过期", "code": "unauthorized"},
                                    status_code=401)
    return await call_next(request)


def _uid(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    return user.get("id") or ""


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _set_session_cookie(response, token: str) -> None:
    response.set_cookie(
        auth.COOKIE_NAME, token,
        max_age=int(config.AUTH_SESSION_DAYS * 86400),
        httponly=True, samesite="lax", secure=config.AUTH_COOKIE_SECURE, path="/",
    )


def _sse(payload: dict) -> str:
    """SSE 帧格式：data: {json}\\n\\n"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# ---------------- 静态页面 ----------------

@app.get("/")
def index():
    # 前端改动频繁，禁掉缓存：否则浏览器拿旧页面，会出现"改了但看起来没生效"的假象
    return FileResponse(WEB_DIR / "index.html",
                        headers={"Cache-Control": "no-store, must-revalidate"})


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "brand": config.BRAND_NAME,
        "llm_model": config.LLM_MODEL,
        "llm_configured": bool(config.LLM_API_KEY),
        "web_search": bool(config.SERPER_API_KEY),
        "embed_provider": config.EMBED_PROVIDER,
        "uploads": len(docsets.list_docsets()),
        "guard_llm_verify": config.GUARD_LLM_VERIFY,
        "profile_enabled": config.PROFILE_ENABLED,
        "auth_enabled": config.AUTH_ENABLED,
    }


# ---------------- 登录 / 注册 ----------------

@app.get("/api/auth/me")
def auth_me(request: Request):
    """当前登录态。未登录也返回 200 + user: null，前端据此决定显示登录页还是工作区。"""
    return {"ok": True, "user": getattr(request.state, "user", None),
            "auth_enabled": config.AUTH_ENABLED}


@app.post("/api/auth/register")
def auth_register(req: RegisterRequest, request: Request):
    """注册成功后直接签发会话 Cookie，无需再登录一次。"""
    if not config.AUTH_ENABLED:
        return JSONResponse({"ok": False, "error": "当前为免登录模式"}, status_code=400)
    try:
        user = auth.register(req.username, req.password, req.display_name)
    except auth.AuthError as e:
        # 只记录失败原因码，不记录密码；方便排查"注册总失败"但不会泄露凭证
        print(f"[auth] register rejected: code={e.code} reason={e.message} "
              f"username_len={len((req.username or '').strip())} password_len={len(req.password or '')}")
        return JSONResponse({"ok": False, "error": e.message, "code": e.code}, status_code=e.status)
    # 升级前遗留的匿名会话/轨迹归首个注册账号，避免历史记录"凭空消失"
    if auth.count_users() == 1:
        store.claim_orphan_conversations(user["id"])
        trace.claim_orphan_traces(user["id"])
    session = auth.create_session(user["id"], request.headers.get("user-agent", ""))
    resp = JSONResponse({"ok": True, "user": user})
    _set_session_cookie(resp, session["token"])
    return resp


@app.post("/api/auth/login")
def auth_login(req: LoginRequest, request: Request):
    if not config.AUTH_ENABLED:
        return JSONResponse({"ok": False, "error": "当前为免登录模式"}, status_code=400)
    ip = _client_ip(request)
    wait = auth.THROTTLE.retry_after(ip, req.username)
    if wait > 0:
        return JSONResponse(
            {"ok": False, "error": f"尝试次数过多，请 {wait} 秒后再试", "code": "too_many_attempts"},
            status_code=429, headers={"Retry-After": str(wait)})
    user = auth.authenticate(req.username, req.password)
    if not user:
        auth.THROTTLE.fail(ip, req.username)
        return JSONResponse({"ok": False, "error": "用户名或密码错误", "code": "bad_credentials"},
                            status_code=401)
    auth.THROTTLE.success(ip, req.username)
    session = auth.create_session(user["id"], request.headers.get("user-agent", ""))
    resp = JSONResponse({"ok": True, "user": user})
    _set_session_cookie(resp, session["token"])
    return resp


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    token = request.cookies.get(auth.COOKIE_NAME)
    if token:
        auth.revoke_session(token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE_NAME, path="/")
    return resp


# ---------------- 可观测：轨迹与聚合指标 ----------------

@app.get("/api/traces")
def list_traces(request: Request, limit: int = 20):
    return {"traces": trace.list_traces(limit, user_id=_uid(request))}


@app.get("/api/traces/{request_id}")
def get_trace(request_id: str, request: Request):
    t = trace.get_trace(request_id, user_id=_uid(request))
    if not t:
        return JSONResponse({"detail": "trace not found"}, status_code=404)
    return t


@app.get("/api/metrics/summary")
def metrics_summary(request: Request, limit: int = 100):
    return trace.summary(limit, user_id=_uid(request))


# ---------------- 客户画像（结构化笔记） ----------------

@app.get("/api/conversations/{cid}/profile")
def get_profile(cid: str, request: Request):
    if not store.get_conversation(cid, user_id=_uid(request)):
        return JSONResponse({"ok": False, "error": "会话不存在"}, status_code=404)
    return profile_tool.snapshot(cid)


@app.delete("/api/conversations/{cid}/profile")
def clear_profile(cid: str, request: Request):
    if not store.get_conversation(cid, user_id=_uid(request)):
        return JSONResponse({"ok": False, "error": "会话不存在"}, status_code=404)
    return {"ok": profile_tool.clear_profile(cid)}


@app.post("/api/rebuild")
def rebuild():
    try:
        stats = build_index()
        return {"ok": True, **stats}
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


# ---------------- 上传资料管理 ----------------
#
# 上传采用「原始字节 + 文件名走 query 参数」而非 multipart：
# 这样不需要 python-multipart 依赖，本机 PyPI 安装慢，能不装就不装。
# 前端用 fetch(url, {method:'POST', body: file}) 直接发文件本体。

@app.post("/api/upload")
async def upload(request: Request, filename: str, scope: str = docsets.DEFAULT_SCOPE):
    """上传一个资料文件并入库。支持 .docx / .md / .txt / .csv。

    scope=temp 为临时资料（服务重启时自动清除），persist 为长期资料（默认）。
    """
    if scope not in docsets.SCOPES:
        return JSONResponse({"ok": False,
                             "error": f"scope 只能是 {' 或 '.join(docsets.SCOPES)}"},
                            status_code=400)
    data = await request.body()
    if not data:
        return JSONResponse({"ok": False, "error": "文件内容为空"}, status_code=400)
    if len(data) > 30 * 1024 * 1024:
        return JSONResponse({"ok": False, "error": "文件超过 30MB 上限"}, status_code=400)
    try:
        meta = docsets.ingest(filename, data, scope=scope)
    except ParseError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"入库失败: {e}"}, status_code=500)
    return {"ok": True, **meta}


@app.get("/api/uploads")
def list_uploads(scope: str | None = None):
    """资料列表。带 scope 时只返回该组（temp / persist）。"""
    return {"uploads": docsets.list_docsets(scope=scope)}


@app.get("/api/uploads/{doc_id}")
def upload_detail(doc_id: str):
    """资料详情：元信息 + 解析全文（超长截断）+ 切块明细。"""
    detail = docsets.docset_detail(doc_id)
    if not detail:
        return JSONResponse({"ok": False, "error": "资料不存在"}, status_code=404)
    return detail


@app.patch("/api/uploads/{doc_id}")
def patch_upload(doc_id: str, req: DocPatch):
    """改展示名，或切换临时 / 长期归属。两者可任选，至少给一个。"""
    if req.name is None and req.scope is None:
        return JSONResponse({"ok": False, "error": "没有要修改的字段"}, status_code=400)
    if not docsets.get_docset(doc_id):
        return JSONResponse({"ok": False, "error": "资料不存在"}, status_code=404)
    try:
        meta = docsets.get_docset(doc_id)
        if req.name is not None:
            meta = docsets.rename_docset(doc_id, req.name)
        if req.scope is not None:
            meta = docsets.set_scope(doc_id, req.scope)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"更新失败: {e}"}, status_code=500)
    return {"ok": True, **meta}


@app.post("/api/uploads/{doc_id}/reindex")
def reindex_upload(doc_id: str):
    """用落盘的原始文件重新解析入库（换了切块参数或解析逻辑后不必重新上传）。"""
    try:
        meta = docsets.reindex_docset(doc_id)
    except ParseError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"重新入库失败: {e}"}, status_code=500)
    return {"ok": True, **meta}


@app.delete("/api/uploads/{doc_id}")
def delete_upload(doc_id: str):
    if not docsets.delete_docset(doc_id):
        return JSONResponse({"ok": False, "error": "资料不存在"}, status_code=404)
    return {"ok": True}


@app.delete("/api/uploads")
def clear_uploads(scope: str | None = None):
    """清空资料。带 scope 时只清该组（temp / persist）。"""
    if scope is not None and scope not in docsets.SCOPES:
        return JSONResponse({"ok": False,
                             "error": f"scope 只能是 {' 或 '.join(docsets.SCOPES)}"},
                            status_code=400)
    return {"ok": True, "deleted": docsets.clear_docsets(scope=scope)}


# ---------------- 会话管理 ----------------

@app.get("/api/conversations")
def list_conversations(request: Request):
    return {"conversations": store.list_conversations(user_id=_uid(request))}


@app.post("/api/conversations")
def create_conversation(request: Request, req: ConversationCreate | None = None):
    return store.create_conversation(req.title if req else None, user_id=_uid(request))


@app.get("/api/conversations/{cid}")
def get_conversation(cid: str, request: Request):
    conv = store.get_conversation(cid, user_id=_uid(request))
    if not conv:
        return JSONResponse({"error": "会话不存在"}, status_code=404)
    return {"conversation": conv, "messages": store.list_messages(cid)}


@app.patch("/api/conversations/{cid}")
def rename_conversation(cid: str, req: ConversationRename, request: Request):
    if not store.rename_conversation(cid, req.title, user_id=_uid(request)):
        return JSONResponse({"error": "会话不存在或标题为空"}, status_code=400)
    return {"ok": True, "conversation": store.get_conversation(cid, user_id=_uid(request))}


@app.delete("/api/conversations/{cid}")
def delete_conversation(cid: str, request: Request):
    if not store.delete_conversation(cid, user_id=_uid(request)):
        return JSONResponse({"error": "会话不存在"}, status_code=404)
    return {"ok": True}


# ---------------- 流式问答 ----------------

@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    """SSE 流式接口。

    事件序列：meta → status/plan/trace/reasoning/content → saved → done
    落库策略：用户提问在流开始前先落库（客户端中断也不会丢提问）；
    助手回答在流结束时整段落库（含思考过程与检索轨迹），便于历史记录还原全过程。
    """
    uid = _uid(request)
    if req.conversation_id:
        conv = store.get_conversation(req.conversation_id, user_id=uid)
        if conv is None:
            # 不存在或属于其他账号：统一 404，不泄露会话是否存在
            return JSONResponse({"error": "会话不存在"}, status_code=404)
    else:
        conv = store.create_conversation(store.derive_title(req.query), user_id=uid)
    cid = conv["id"]

    # 在写入本轮提问之前取历史，拿到的就是「上一轮为止」的上下文
    history = store.recent_history(cid)
    store.add_message(cid, "user", req.query)
    request_id = uuid.uuid4().hex[:12]

    def event_stream():
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        traces: list[dict] = []
        error_text: str | None = None
        guardrail_action = ""

        yield _sse({"event": "meta", "conversation_id": cid, "title": conv["title"],
                    "request_id": request_id})
        try:
            for evt in agent(req.query, use_reflection=req.reflection, history=history,
                             doc_id=req.doc_id, conversation_id=cid, request_id=request_id,
                             user_id=uid):
                kind = evt.get("event")
                if kind == "content":
                    content_parts.append(evt.get("text", ""))
                elif kind == "reasoning":
                    reasoning_parts.append(evt.get("text", ""))
                elif kind == "trace":
                    # 落库时去掉完整证据原文（体积大，完整内容在 trace store / 响应事件里），只保留可展示摘要
                    slim = [{k: v for k, v in s.items() if k != "evidence"} for s in evt.get("steps", [])]
                    traces.append({"round": evt.get("round", "plan"), "steps": slim})
                elif kind == "guardrail":
                    guardrail_action = evt.get("action", guardrail_action)
                elif kind == "done":
                    guardrail_action = evt.get("guardrail_action", guardrail_action)
                elif kind == "error":
                    error_text = evt.get("text")
                yield _sse(evt)
        except Exception as e:  # noqa: BLE001
            error_text = str(e)
            yield _sse({"event": "error", "text": error_text})
        finally:
            answer = "".join(content_parts)
            stored = False
            if answer.strip():
                # 会话可能在生成期间被删掉（前端已拦，接口层也要兜住）。
                # 落库失败绝不能吞掉 saved 事件，否则前端会一直停在"生成中"。
                try:
                    store.add_message(cid, "assistant", answer,
                                      "".join(reasoning_parts), traces)
                    stored = True
                except Exception as e:  # noqa: BLE001
                    print(f"[server] 助手回答落库失败（会话可能已被删除）: {e}")
            try:
                conv_now = store.get_conversation(cid) or {}
            except Exception:  # noqa: BLE001
                conv_now = {}
            yield _sse({"event": "saved", "conversation_id": cid, "request_id": request_id,
                        "guardrail_action": guardrail_action,
                        "message_count": conv_now.get("message_count", 0),
                        "stored": stored, "error": error_text})

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


if __name__ == "__main__":
    # 端口读 config（PORT 环境变量），默认 8000；被占用时可 PORT=8010 ./start.sh
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="info")
