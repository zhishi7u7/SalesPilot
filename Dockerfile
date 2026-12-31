# SalesPilot 智能销售助手 —— 运行镜像
#
# 构建：docker build -t salespilot .
# 运行：docker run --rm -p 8000:8000 \
#         -e LLM_API_KEY=xxx -e LLM_BASE_URL=https://api.deepseek.com/v1 \
#         -e LLM_MODEL=deepseek-v4.1-flash-1214 \
#         -v salespilot-data:/app/data \
#         salespilot
#
# 说明：
#   · 默认 EMBED_PROVIDER=none，走 BM25 检索，不下载本地向量模型（镜像因此可控在 ~1.5GB 内）。
#   · 需要向量检索时挂载 requirements-embed.txt 的依赖并把 EMBED_PROVIDER 改成对应值。
#   · 会话 / 画像 / 上传资料 / 向量库都在 /app/data，用 volume 持久化。
#   · 密钥只从环境变量注入，不写进镜像。

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    EMBED_PROVIDER=none \
    CHROMA_DIR=/app/data/chroma \
    DATA_DIR=/app/data \
    UPLOAD_DIR=/app/data/uploads \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

# 先装依赖，利用镜像层缓存：改代码不会触发重装
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY knowledge/ ./knowledge/
COPY packs/ ./packs/
COPY web/ ./web/
COPY scripts/ ./scripts/
COPY server.py ./
COPY .env.example ./

# 数据目录交给 volume，容器内先建好并给非 root 用户
RUN useradd --create-home --uid 10001 sp \
    && mkdir -p /app/data/chroma /app/data/uploads \
    && chown -R sp:sp /app
USER sp

VOLUME ["/app/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status==200 else 1)"

# 首次启动自动建索引（BM25 通道，无需向量模型）；volume 里已有索引则跳过
CMD ["sh", "-c", "if [ ! -d /app/data/chroma ]; then python scripts/build_index.py; fi; exec python server.py"]
