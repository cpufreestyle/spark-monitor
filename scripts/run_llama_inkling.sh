#!/bin/bash
# run_llama_inkling.sh — 在 DGX 上启动 llama-server 服务 Inkling-2-Mini GGUF
# 端口 8014；-ngl 0 为纯 CPU 模式（GB10 统一内存，llama.cpp CUDA 版未编译时的稳妥起点）
# 日志: /tmp/llama_server.log
set -u

MODEL=/home/Developer/spark/models/Inkling-2-Mini-UD-Q8_K_XL.gguf
BIN=/home/Developer/llama.cpp/build/bin/llama-server
PORT=8014

[ -f "$MODEL" ] || { echo "缺少模型: $MODEL"; exit 1; }
[ -x "$BIN" ] || { echo "缺少 llama-server: $BIN"; exit 1; }

pkill -f "llama-server.*${PORT}" 2>/dev/null && sleep 1

cd "$(dirname "$BIN")"
setsid "$BIN" \
  -m "$MODEL" \
  --host 0.0.0.0 --port "$PORT" \
  -ngl 0 -c 8192 -t 16 \
  --alias inkling-2-mini \
  < /dev/null > /tmp/llama_server.log 2>&1 &

sleep 4
if pgrep -f "llama-server.*${PORT}" >/dev/null; then
  echo "llama-server 已启动 (PID $(pgrep -f "llama-server.*${PORT}" | head -1))"
else
  echo "启动失败，日志:"
  tail -8 /tmp/llama_server.log
  exit 1
fi
