#!/bin/bash
# SalesPilot 一键启动脚本
# 用法:
#   ./start.sh             首次运行会自动建索引
#   ./start.sh --rebuild   知识库更新后重建索引
#   PORT=8010 ./start.sh   指定端口（默认 8000；被占用时换一个即可）
cd "$(dirname "$0")"

PY=./.venv/bin/python
PORT=${PORT:-8000}
HOST=${HOST:-127.0.0.1}

if [ ! -f "$PY" ]; then
  echo "未找到虚拟环境，请先运行: python3 -m venv .venv && ./.venv/bin/pip install -r requirements.txt"
  exit 1
fi

if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "端口 $PORT 已被占用。换一个端口启动，例如: PORT=8010 ./start.sh"
  exit 1
fi

if [ ! -d "data/chroma" ] || [ "$1" = "--rebuild" ]; then
  echo "==> 构建知识库索引..."
  $PY scripts/build_index.py || { echo "建索引失败"; exit 1; }
fi

echo "==> 启动服务: http://$HOST:$PORT"
exec $PY server.py
