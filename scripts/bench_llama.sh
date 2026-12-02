#!/bin/bash
# bench_llama.sh — 在 DGX 上对比 llama-server 多组配置的生成速度
# 依赖: tmux、curl、python3（仅用于解析 JSON）
# 用法: bash bench_llama.sh
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
SERVE="$HERE/llama_bench_serve.sh"
PORT=8015
TMUX=llamabench
LOG=/tmp/llamabench.log
PROMPT='Explain how GPU memory works in one paragraph:'

wait_ready() {
  local i
  for i in $(seq 1 60); do
    if [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:${PORT}/health")" = "200" ]; then
      return 0
    fi
    sleep 3
  done
  return 1
}

measure() {
  local resp tps
  resp=$(curl -s --max-time 300 "http://127.0.0.1:${PORT}/completion" \
    -H 'Content-Type: application/json' \
    -d "{\"prompt\":\"${PROMPT}\",\"n_predict\":128,\"temperature\":0,\"cache_prompt\":false}")
  tps=$(printf '%s' "$resp" | python3 -c "
import sys, json
try:
    t = json.load(sys.stdin).get('timings') or {}
    print(round(t.get('predicted_per_second', 0), 1), round(t.get('prompt_per_second', 0), 0))
except Exception:
    print('0 0')
")
  printf '%s' "$tps"
}

declare -a LABELS=(
  "A 当前基线 (fa auto, ub512, t8)"
  "B flash-attn on + ub2048 + t16"
  "C fa on + ub2048 + t20 + KV q8_0"
  "D fa on + ub1024 + t16 + 单槽"
)

CONFIGS="${*:-A B C D}"

echo "============================================================"
echo " llama-server 配置基准（模型 Inkling-2-Mini）"
echo "============================================================"

for CFG in $CONFIGS; do
  echo
  echo "=== ${CFG} ==="
  tmux kill-session -t "$TMUX" 2>/dev/null
  sleep 2
  tmux new-session -d -s "$TMUX" "$SERVE" "$CFG"

  if ! wait_ready; then
    echo "  ❌ 启动失败:"
    grep -iE 'error|failed|out of memory' "$LOG" 2>/dev/null | tail -3 | cut -c1-140
    continue
  fi

  sleep 3
  read -r GEN PROMPT_TPS <<< "$(measure)"
  echo "  ✅ 生成 ${GEN} tok/s | 提示处理 ${PROMPT_TPS} tok/s"
done

tmux kill-session -t "$TMUX" 2>/dev/null

echo
echo "============================================================"
echo " 配置说明（详见 llama_bench_serve.sh）"
echo "============================================================"
for L in "${LABELS[@]}"; do
  echo "  $L"
done
