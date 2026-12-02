#!/bin/bash
# run_probe.sh — 在容器内跑 Inkling 模块结构探查（CPU，随机初始化，不加载权重）
set -euo pipefail
docker run --rm --name inkling2-probe --shm-size=8g \
  -v /home/Developer/spark/models:/models \
  -v /home/Developer/spark/train:/train \
  --entrypoint bash nvcr.io/nvidia/nemo-automodel:26.10.00 \
  -c 'python3 -m pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple "transformers==5.24.0" | tail -1
      python3 -c "import transformers; print(\"version:\", transformers.__version__)"
      python3 /train/probe_inkling_modules.py 2>&1 | tail -30'
