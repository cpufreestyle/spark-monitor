#!/bin/bash
# run_inkling_training_v6.sh — 第六轮起：训练与推理共存模式
# 前提: vLLM systemd 服务（0.45 内存上限）已运行；本脚本不再停任何服务
# 用法: bash run_inkling_training_v6.sh [数据jsonl] [输出目录] [epochs]
#   默认: /train/ops_train_v5.jsonl  output_v6  6
set -euo pipefail

DATA="${1:-/home/Developer/spark/train/ops_train_v5.jsonl}"
OUT="${2:-/home/Developer/spark/train/output_v6}"
EPOCHS="${3:-6}"
BASENAME=$(basename "$OUT")

echo "== 共存模式训练（vLLM 不中断）=="
curl -s -o /dev/null -w 'vLLM health=%{http_code}\n' -m 5 http://127.0.0.1:8014/health
systemctl --user is-active inkling-vllm && echo "systemd 服务正常"
free -g | awk 'NR==2 {print "mem: used=" $3 "G free=" $4 "G"}'

echo "== 启动训练容器（后台，与 vLLM 共存）=="
nohup docker run --rm --name "inkling2-train-${BASENAME}" --gpus all --shm-size=8g \
  -v /home/Developer/spark/models:/models \
  -v /home/Developer/spark/train:/train \
  --entrypoint bash nvcr.io/nvidia/nemo-automodel:26.10.00 \
  -c 'set -e
      python3 -m pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple "transformers==5.24.0" "trl>=0.30" "peft>=0.22"
      python3 -c "import transformers; assert transformers.__version__ >= \"5.24\"; from transformers.models.auto.configuration_auto import CONFIG_MAPPING; assert \"inkling2_loop\" in CONFIG_MAPPING; print(\"ENV-VERIFIED\", transformers.__version__)"
      PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
      python3 /train/train_inkling2_lora.py \
        --model /models/Inkling-2-Mini \
        --data '"$DATA"' \
        --out '"$OUT"' \
        --epochs '"$EPOCHS" \
  > "/tmp/inkling_train_${BASENAME}.log" 2>&1 &

sleep 5
ps aux | grep -v grep | grep -q "inkling2-train-${BASENAME}" && echo "  训练容器已启动（vLLM 不受影响）" || { echo "  启动失败:"; tail -5 "/tmp/inkling_train_${BASENAME}.log"; exit 1; }
echo "== 完成：日志 /tmp/inkling_train_${BASENAME}.log =="
echo "  训练完成后适配器转换挂载（convert 逻辑见 HANDOFF §16.1）"
