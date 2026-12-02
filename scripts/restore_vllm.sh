#!/bin/bash
# restore_vllm.sh — 恢复 vLLM 到原配置（不含 LoRA），用于 LoRA 加载失败时回退
set -u

VENV=/home/Developer/vllm/.venv
MODEL=/home/Developer/spark/models/Inkling-2-Mini
LOG=/tmp/vllm_inkling_restore.log
PORT=8014
SPEC='{"method":"dspark","num_speculative_tokens":7,"draft_sample_method":"probabilistic"}'

echo "== 清理旧实例 =="
pkill -9 -f "vllm serve $MODEL" 2>/dev/null && echo "  已清理" || echo "  无实例"
sleep 5

echo "== 启动（原配置，无 LoRA）=="
nohup setsid "$VENV/bin/vllm" serve "$MODEL" \
  --host 0.0.0.0 --port "$PORT" \
  --served-model-name inkling-2-mini \
  --tensor-parallel-size 1 \
  --max-model-len 1048576 \
  --kv-cache-dtype fp8 \
  --reasoning-parser inkling \
  --enable-auto-tool-choice \
  --tool-call-parser inkling \
  --speculative-config "$SPEC" \
  > "$LOG" 2>&1 &

sleep 15
pgrep -f "vllm serve $MODEL" >/dev/null 2>&1 && echo "  已启动，日志 $LOG" || { echo "  启动失败"; tail -10 "$LOG"; }
