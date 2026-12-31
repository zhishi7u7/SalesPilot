"""SalesPilot 全局配置：从 .env / 环境变量读取，提供默认值。"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
# 数据目录：所有运行数据默认落在 DATA_DIR 下，集成测试用临时 DATA_DIR 隔离真实库
DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR / "data")))


def _load_env_file():
    env_path = BASE_DIR / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


_load_env_file()

# ---------- LLM（OpenAI 兼容协议） ----------
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com")
LLM_MODEL = os.environ.get("LLM_MODEL", "deepseek-flash")
# 模型锁定：非空时只允许使用该模型，任何其他模型名都会被拒绝
LLM_MODEL_LOCK = os.environ.get("LLM_MODEL_LOCK", "")

if LLM_MODEL_LOCK and LLM_MODEL != LLM_MODEL_LOCK:
    raise RuntimeError(
        f"模型已锁定为 {LLM_MODEL_LOCK}，但 LLM_MODEL={LLM_MODEL}，配置冲突，拒绝启动。"
    )

# ---------- 产品/品牌定制 ----------
BRAND_NAME = os.environ.get("BRAND_NAME", "广汽传祺ES9")
KNOWLEDGE_DIR = os.environ.get("KNOWLEDGE_DIR", str(BASE_DIR / "knowledge"))

# ---------- 向量库 ----------
CHROMA_DIR = os.environ.get("CHROMA_DIR", str(DATA_DIR / "chroma"))
COLLECTION_NAME = os.environ.get("COLLECTION_NAME", "sales_knowledge")
WEB_CACHE_COLLECTION = os.environ.get("WEB_CACHE_COLLECTION", "web_search_cache")

# ---------- 嵌入模型 ----------
# none = 纯 BM25（默认，零模型下载、CI 与评测同口径）；
# local = 本地 bge-small-zh-v1.5（ModelScope 首次启动会下载，需重建索引）
EMBED_PROVIDER = os.environ.get("EMBED_PROVIDER", "none")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "AI-ModelScope/bge-small-zh-v1.5")

# ---------- 网络搜索（可选） ----------
SERPER_API_KEY = os.environ.get("SERPER_API_KEY", "")

# ---------- 切块（结构化自适应，实现见 app/chunker.py）----------
# CHUNK_SIZE 在新实现里是「单块上限」而不是固定切块长度：块边界由文档结构（标题/表格/问答对）决定。
# 实测该值对召回敏感：400 会让长章节被拆碎、命中@5 从 11/15 掉到 9/15；500 是当前最优。
CHUNK_SIZE = int(os.environ.get("CHUNK_SIZE", "500"))
# 结构化切块按语义边界断开，不再需要字符级重叠（旧实现 80 字重叠造成 23% 语料重复）。
# 保留这个键只是为了兼容旧 .env，新切块器只在兜底硬切时使用固定的小重叠。
CHUNK_OVERLAP = int(os.environ.get("CHUNK_OVERLAP", "0"))

# ---------- 会话持久化 ----------
CONVERSATION_DB = os.environ.get("CONVERSATION_DB", str(DATA_DIR / "conversations.db"))
# 注入 prompt 的最近对话条数（条），越大越连贯但越费 token
HISTORY_MESSAGES = int(os.environ.get("HISTORY_MESSAGES", "6"))

# ---------- 服务监听 ----------
# 端口可配：默认 8000；被占用时用 PORT=8010 ./start.sh 启动，避免硬编码冲突
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))

# ---------- 护栏 / 可观测 ----------
# 高风险答案是否启用 LLM 复核（规则层始终启用；设为 0 可关闭以省 token）
GUARD_LLM_VERIFY = os.environ.get("GUARD_LLM_VERIFY", "1") not in ("0", "false", "False", "off", "")
# 逐 span 轨迹库（与 conversations.db 分开，便于独立清理与统计）
TRACE_DB = os.environ.get("TRACE_DB", str(DATA_DIR / "traces.db"))
# 客户画像槽位笔记（SQLite 表存在 conversations.db 中）
PROFILE_ENABLED = os.environ.get("PROFILE_ENABLED", "1") not in ("0", "false", "False", "off", "")
# 历史压缩：超过 HISTORY_MESSAGES 的更早消息压成一段摘要（1 开 0 关）
HISTORY_COMPACT = os.environ.get("HISTORY_COMPACT", "1") not in ("0", "false", "False", "off", "")

# ---------- 账号 / 登录注册 ----------
# 默认开启登录；AUTH_ENABLED=0 时退化为单用户本地模式（不校验 Cookie，所有数据归 local 账号）
AUTH_ENABLED = os.environ.get("AUTH_ENABLED", "1") not in ("0", "false", "False", "off", "")
# 账号库单独存放（密码哈希 + 会话），与业务库分离，便于单独备份/清理
AUTH_DB = os.environ.get("AUTH_DB", str(DATA_DIR / "auth.db"))
# 登录会话有效期（天）；Cookie 为 HttpOnly + SameSite=Lax
AUTH_SESSION_DAYS = int(os.environ.get("AUTH_SESSION_DAYS", "7"))
# 仅在 HTTPS 部署时置 1（本地 http://127.0.0.1 保持 0，否则浏览器不回传 Cookie）
AUTH_COOKIE_SECURE = os.environ.get("AUTH_COOKIE_SECURE", "0") not in ("0", "false", "False", "off", "")

# ---------- 注册限流 ----------
# 同一 IP 在窗口内最多注册尝试次数；超限返回 429 + Retry-After
REGISTER_RATE_LIMIT = int(os.environ.get("REGISTER_RATE_LIMIT", "10"))
REGISTER_RATE_WINDOW = int(os.environ.get("REGISTER_RATE_WINDOW", "3600"))


# ---------- 车型包（多品牌泛化） ----------
# SALES_PACK 选择 packs/<id>/pack.json；默认 es9 与历史版本完全兼容。
SALES_PACK = os.environ.get("SALES_PACK", "es9")
# 延迟导入避免循环：packs.activate 会把品牌/知识目录/集合名写回本模块
from app import packs as _packs  # noqa: E402

_packs.activate(SALES_PACK, env_overrides=(SALES_PACK == "es9"))
