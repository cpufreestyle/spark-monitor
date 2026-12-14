#!/bin/bash
# coexist_trial.sh — 共存验证：vLLM(systemd, 0.45 上限) 在线时启动 1-epoch 小训练
# 成功判据: 训练容器分配内存不失败、loss 正常输出、vLLM 8014 全程 health 200
set -u

nohup docker run --rm --name inkling2-coexist --gpus all --shm-size=8g \
  -v /home/Developer/spark/models:/models \
  -v /home/Developer/spark/train:/train \
  --entrypoint bash nvcr.io/nvidia/nemo-automodel:26.10.00 \
  -c 'set -e
      python3 -m pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple "transformers==5.24.0" "trl>=0.30" "peft>=0.22" >/dev/null 2>&1
      PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True python3 /train/train_inkling2_lora.py \
        --model /models/Inkling-2-Mini \
        --data /train/ops_train_v5.jsonl \
        --out /train/output_coexist \
        --epochs 1' \
  > /tmp/inkling_coexist.log 2>&1 &

sleep 10
docker ps --filter name=inkling2-coexist --format '{{.Status}}' | head -1
free -g | awk 'NR==2 {print "mem_used=" $3 "G free=" $4 "G"}'
