#!/bin/bash
# run_inkling_training_v4.sh — 第四轮训练：68 条数据（含多角色多格式任务）、6 epoch，结束后自动恢复 27B
# 基于 v3 脚本模板，替换数据路径（ops_train_v4.jsonl）与输出目录（output_v4）
# 流程: 停 27B（单大模型硬规则）→ 训练 → 无条件恢复 27B（无论成败）
set -euo pipefail

echo "== [1/3] 停止 27B 推理容器（训练需独占资源）=="
docker stop -t 10 qwen3-8-27b >/dev/null 2>&1 && echo "  27B 已停止" || echo "  27B 本就未运行"
docker rm -f qwen3-8-27b >/dev/null 2>&1 || true
free -g | head -2 | tail -1

echo "== [2/3] 启动训练容器（后台）=="
nohup docker run --rm --name inkling2-train --gpus all --shm-size=8g \
  -v /home/Developer/spark/models:/models \
  -v /home/Developer/spark/train:/train \
  --entrypoint bash nvcr.io/nvidia/nemo-automodel:26.10.00 \
  -c 'set -e
      python3 -m pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple "transformers==5.24.0" "trl>=0.30" "peft>=0.22"
      python3 -c "import transformers; assert transformers.__version__ >= \"5.24\", \"transformers 版本不对: \"+transformers.__version__; from transformers.models.auto.configuration_auto import CONFIG_MAPPING; assert \"inkling2_loop\" in CONFIG_MAPPING, \"架构未识别\"; print(\"ENV-VERIFIED transformers\", transformers.__version__)"
      PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
      python3 /train/train_inkling2_lora.py \
        --model /models/Inkling-2-Mini \
        --data /train/ops_train_v4.jsonl \
        --out /train/output_v4 \
        --epochs 6' \
  > /tmp/inkling_train_v4.log 2>&1 &

sleep 5
ps aux | grep -v grep | grep -q 'inkling2-train' && echo "  训练容器已启动" || { echo "  启动失败:"; tail -5 /tmp/inkling_train_v4.log; exit 1; }

echo "== [3/3] 等待训练结束并恢复 27B（后台守护）=="
nohup bash -c '
  while docker ps --filter name=inkling2-train --format "{{.Status}}" | grep -q Up; do sleep 20; done
  echo "[$(date +%H:%M:%S)] 训练容器退出，恢复 27B..."
  docker run -d --name qwen3-8-27b --gpus all --network host \
    -v /home/Developer/spark/models:/models vllm/vllm-openai:v0.22.1-legacy \
    --model /models/Qwen3.8-27B --host 0.0.0.0 --port 8010 --trust-remote-code \
    --max-model-len 32768 --gpu-memory-utilization 0.75 --max-num-seqs 128
  for i in $(seq 1 30); do
    sleep 15
    code=$(curl -s --max-time 3 -o /dev/null -w "%{http_code}" http://127.0.0.1:8010/health)
    [ "$code" = "200" ] && { echo "[$(date +%H:%M:%S)] 27B 恢复 ✅ (health 200)"; exit 0; }
  done
  echo "27B 恢复超时，需人工检查"
' > /tmp/restore_27b_v4.log 2>&1 &

echo "  恢复守护已挂起（训练结束自动拉回 27B，日志 /tmp/restore_27b_v4.log）"
echo "  训练日志: /tmp/inkling_train_v4.log"
