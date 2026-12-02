#!/bin/bash
# switch_llama_q4.sh — 一键切换：停 vLLM -> 起 Q4 llama-server @8014
# 用途：想要 Q4 快速推理时运行；恢复 vLLM 用 ~/start_vllm_lora.sh
# 依据: 2026-12-02 Q4/Q8 对比（Q4 快 23% 质量不逊，见 HANDOFF §16.3）
set -u

pkill -f '[v]llm serve' 2>/dev/null
sleep 6
tmux kill-session -t inkling 2>/dev/null
sleep 2

tmux new-session -d -s inkling 'cd /home/Developer/llama.cpp/build-cuda/bin && ./llama-server -m /home/Developer/spark/models/Inkling-2-Mini-UD-Q4_K_XL.gguf --host 0.0.0.0 --port 8014 -ngl 99 --ctx-size 1048576 -t 8 --alias inkling-2-mini >> /tmp/llama_server_cuda.log 2>&1'

for i in $(seq 1 40); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:8014/health)" = "200" ] && { echo "Q4 就绪 @8014"; exit 0; }
  sleep 3
done
echo "启动超时，查日志 /tmp/llama_server_cuda.log"
exit 1
