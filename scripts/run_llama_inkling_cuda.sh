#!/bin/bash
# run_llama_inkling_cuda.sh — 启动 CUDA 版 llama-server（Inkling-2-Mini GGUF 全层上 GPU）
# 端口 8014；-ngl 99 = 全部层放 GPU（Q8 模型 22.9G + KV cache ≈ 25-27G 显存）
# 与 vLLM 27B（81.5G）共存：合计 < 121G 统一内存
# 停 CPU 版（若在跑），起 CUDA 版；日志 /tmp/llama_server_cuda.log
set -u

MODEL=/home/Developer/spark/models/Inkling-2-Mini-UD-Q8_K_XL.gguf
BIN=/home/Developer/llama.cpp/build-cuda/bin/llama-server
PORT=8014

[ -x "$BIN" ] || { echo "缺少 CUDA 版 llama-server: $BIN"; exit 1; }
[ -f "$MODEL" ] || { echo "缺少模型: $MODEL"; exit 1; }

pkill -f "llama-server.*${PORT}" 2>/dev/null && sleep 1

export LD_LIBRARY_PATH=/usr/local/cuda/lib64:$LD_LIBRARY_PATH
cd "$(dirname "$BIN")"
setsid "$BIN" \
  -m "$MODEL" \
  --host 0.0.0.0 --port "$PORT" \
  -ngl 99 -c 8192 -t 8 \
  --alias inkling-2-mini \
  < /dev/null > /tmp/llama_server_cuda.log 2>&1 &

sleep 4
pgrep -f "llama-server.*${PORT}" >/dev/null && echo "CUDA llama-server 已启动" || { echo "启动失败:"; tail -8 /tmp/llama_server_cuda.log; exit 1; }
