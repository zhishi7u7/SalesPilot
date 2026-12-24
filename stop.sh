#!/bin/bash
# SalesPilot 停止脚本：关闭本项目在 PORT（默认 8000）上的服务进程
# 只处理命令行包含 server.py 的进程，避免误杀占用同一端口的其他项目
cd "$(dirname "$0")"

PORT=${PORT:-8000}
PIDS=$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null)
if [ -z "$PIDS" ]; then
  echo "服务未在运行（端口 $PORT 无监听）"
  exit 0
fi

STOPPED=0
for PID in $PIDS; do
  CMD=$(ps -p "$PID" -o command= 2>/dev/null)
  if [[ "$CMD" != *"server.py"* ]]; then
    echo "端口 $PORT 被其他进程占用（PID $PID: $CMD），不是 SalesPilot，跳过"
    continue
  fi
  echo "正在停止 SalesPilot PID: $PID"
  kill "$PID" 2>/dev/null
  STOPPED=1
done

sleep 1
for PID in $PIDS; do
  CMD=$(ps -p "$PID" -o command= 2>/dev/null)
  if [[ "$CMD" == *"server.py"* ]] && kill -0 "$PID" 2>/dev/null; then
    echo "普通停止失败，强制结束 PID: $PID"
    kill -9 "$PID" 2>/dev/null
  fi
done
[ "$STOPPED" = "1" ] && echo "已停止" || echo "没有停止任何 SalesPilot 进程"
