#!/bin/bash
# run_inkling_training_v5.sh — 第五轮训练：78 条数据（+10 条 2026-12-02 真实事件）、6 epoch
# 变更点 vs v4: 停的对象从 27B 容器改为当前生产 vLLM（源码版 inkling，tmux 会话 inkling）
# 流程: 停 vLLM → 训练 → 无条件恢复 vLLM（start_vllm_lora.sh）
set -euo pipefail

echo "== [1/3] 停止生产 vLLM（训练需独占资源）=="
pkill -f '[v]llm serve' >/dev/null 2>&1 && echo "  vLLM 已停止" || echo "  vLLM 本就未运行"
tmux kill-session -t inkling 2>/dev/null || true
sleep 5
free -g | head -2 | tail -1

echo "== [2/3] 启动训练容器（后台）=="
nohup docker run --rm --name inkling2-train --gpus all --shm-size=8g \
  -v /home/Developer/spark/models:/models \
  -v /home/Developer/spark/train:/train \
  --entrypoint bash nvcr.io/nvidia/nemo-automodel:26.10.00 \
  -c 'set -e
      python3 -m pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple "transformers==5.24.0" "trl>=0.30" "peft>=0.22"
      python3 -c "import transformers; assert transformers.__version__ >= \"5.24\"; from transformers.models.auto.configuration_auto import CONFIG_MAPPING; assert \"inkling2_loop\" in CONFIG_MAPPING; print(\"ENV-VERIFIED\", transformers.__version__)"
      PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
      python3 /train/train_inkling2_lora.py \
        --model /models/Inkling-2-Mini \
        --data /train/ops_train_v5.jsonl \
        --out /train/output_v5 \
        --epochs 6' \
  > /tmp/inkling_train_v5.log 2>&1 &

sleep 5
ps aux | grep -v grep | grep -q 'inkling2-train' && echo "  训练容器已启动" || { echo "  启动失败:"; tail -5 /tmp/inkling_train_v5.log; exit 1; }

echo "== [3/3] 守护：训练结束后恢复 vLLM =="
nohup bash -c '
  while docker ps --filter name=inkling2-train --format "{{.Status}}" | grep -q Up; do sleep 20; done
  echo "[$(date +%H:%M:%S)] 训练容器退出，恢复 vLLM..."
  tmux kill-session -t inkling 2>/dev/null
  tmux new-session -d -s inkling "bash /home/Developer/start_vllm_lora.sh > /tmp/vllm_restore_v5.log 2>&1"
  echo "[$(date +%H:%M:%S)] 恢复命令已发" >> /tmp/inkling_train_v5.log
' > /tmp/inkling_guard_v5.log 2>&1 &
echo "  守护已挂（日志 /tmp/inkling_guard_v5.log）"
echo "== 完成：训练日志 /tmp/inkling_train_v5.log =="
