#!/bin/bash
# llama_bench_serve.sh — 基准测试用的 llama-server 启动器
# 用法: llama_bench_serve.sh <A|B|C|D>
# 说明: 配置代号到启动参数的映射在本脚本内，调用方只传一个代号，不传任意参数
set -eu

BIN_DIR=/home/Developer/llama.cpp/build-cuda/bin
MODEL_Q8=/home/Developer/spark/models/Inkling-2-Mini-UD-Q8_K_XL.gguf
MODEL_Q4=/home/Developer/spark/models/Inkling-2-Mini-UD-Q4_K_XL.gguf
HOST=127.0.0.1
PORT=8015
CTX=32768
LOG=/tmp/llamabench.log

CFG="${1:-A}"
MODEL="$MODEL_Q8"

case "$CFG" in
  A) EXTRA=(-fa auto -ub 512  -t 8) ;;                                  # Q8 当前生产配置
  B) EXTRA=(-fa on   -ub 2048 -t 16) ;;                                 # Q8 flash-attn + 大 ubatch
  C) EXTRA=(-fa on   -ub 2048 -t 20 -ctk q8_0 -ctv q8_0) ;;             # Q8 + KV 量化
  D) EXTRA=(-fa on   -ub 1024 -t 16 -np 1) ;;                           # Q8 单槽
  E) MODEL="$MODEL_Q4"; EXTRA=(-fa auto -ub 512 -t 8) ;;                # Q4 生产同款参数
  F) MODEL="$MODEL_Q4"; EXTRA=(-fa on -ub 2048 -t 16) ;;               # Q4 + 调优参数
  *) echo "未知配置代号: $CFG" >&2; exit 2 ;;
esac

cd "$BIN_DIR"
exec ./llama-server \
  -m "$MODEL" \
  --host "$HOST" \
  --port "$PORT" \
  -ngl 99 \
  -c "$CTX" \
  "${EXTRA[@]}" \
  > "$LOG" 2>&1
