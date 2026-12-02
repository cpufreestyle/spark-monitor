#!/bin/bash
# start_vllm_lora.sh — 用原配置 + LoRA 支持重启 vLLM（Inkling-2-Mini）
# 原配置来自运行中的实例（含 FP8 KV cache）
# 适配器: lora_ops_v4_vllm = lora_ops_v4 经 convert 逻辑重映射
#   （q/k/v/o_proj → wq_du/wk_dv/wv_dv/wo_ud，message_gate 12 模块已丢弃——vLLM 无对应目标）
set -u

VENV=/home/Developer/vllm/.venv
MODEL=/home/Developer/spark/models/Inkling-2-Mini
LORA_DIR=/home/Developer/spark/train/lora_ops_v4_vllm
LOG=/tmp/vllm_inkling_lora.log
PORT=8014
SPEC='{"method":"dspark","num_speculative_tokens":7,"draft_sample_method":"probabilistic"}'

[ -x "$VENV/bin/vllm" ] || { echo "缺少 vllm: $VENV/bin/vllm"; exit 1; }
[ -f "$LORA_DIR/adapter_config.json" ] || { echo "缺少适配器: $LORA_DIR"; exit 1; }

echo "== 停止旧实例 =="
pkill -f "vllm serve $MODEL" 2>/dev/null && echo "  已发送停止信号" || echo "  无旧实例"
for _ in $(seq 1 30); do
  pgrep -f "vllm serve $MODEL" >/dev/null 2>&1 || break
  sleep 2
done
pgrep -f "vllm serve $MODEL" >/dev/null 2>&1 && { echo "  旧实例仍在，强制"; pkill -9 -f "vllm serve $MODEL"; sleep 3; }

echo "== 启动新实例（含 LoRA）=="
nohup setsid "$VENV/bin/vllm" serve "$MODEL" \
  --host 0.0.0.0 --port "$PORT" \
  --served-model-name inkling-2-mini \
  --tensor-parallel-size 1 \
  --max-model-len 1048576 \
  --kv-cache-dtype fp8 \
  --reasoning-parser inkling \
  --enable-auto-tool-choice \
  --tool-call-parser inkling \
  --enable-lora --max-lora-rank 32 \
  --lora-modules "ops-helper=$LORA_DIR" \
  --speculative-config "$SPEC" \
  > "$LOG" 2>&1 &

sleep 20
if pgrep -f "vllm serve $MODEL" >/dev/null 2>&1; then
  echo "  进程已启动，日志: $LOG"
  tail -5 "$LOG" | cut -c1-140
else
  echo "  ❌ 启动失败，日志尾部:"
  tail -20 "$LOG" | cut -c1-160
  exit 1
fi
