#!/bin/bash
# run_inkling_training.sh — 在 DGX 上启动 Inkling-2-Mini LoRA 训练容器（后台）
# 前置: NeMo 镜像已拉取；27B 容器已停；数据与训练脚本已在 /home/Developer/spark/train/
# 注意: 必须 python3 -m pip 显式绑定解释器（容器有 /opt/venv，裸 pip 可能装错环境）
set -euo pipefail

nohup docker run --rm --name inkling2-train --gpus all --shm-size=8g \
  -v /home/Developer/spark/models:/models \
  -v /home/Developer/spark/train:/train \
  --entrypoint bash nvcr.io/nvidia/nemo-automodel:26.10.00 \
  -c 'set -e
      which python3
      python3 -m pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple "transformers==5.24.0" "trl>=0.30" "peft>=0.22"
      python3 -c "import transformers; assert transformers.__version__ >= \"5.24\", \"transformers 版本不对: \"+transformers.__version__; from transformers.models.auto.configuration_auto import CONFIG_MAPPING; assert \"inkling2_loop\" in CONFIG_MAPPING, \"架构未识别\"; print(\"ENV-VERIFIED transformers\", transformers.__version__)"
      PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
      python3 /train/train_inkling2_lora.py \
        --model /models/Inkling-2-Mini \
        --data /train/ops_train.jsonl \
        --out /train/output' \
  > /tmp/inkling_train.log 2>&1 &

sleep 5
if ps aux | grep -v grep | grep -q 'inkling2-train'; then
  echo "训练容器已启动(后台)"
else
  echo "启动失败，日志尾部:"
  tail -5 /tmp/inkling_train.log
  exit 1
fi
tail -2 /tmp/inkling_train.log | cut -c1-130
