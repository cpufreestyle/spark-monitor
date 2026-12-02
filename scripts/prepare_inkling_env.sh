#!/bin/bash
# prepare_env.sh — 容器内环境准备（在 nemo-automodel:26.10.00 基座上装 Inkling-2 支持栈）
# 用法: 由宿主机以 docker exec / docker run 挂载后执行
set -euo pipefail

echo "== 基线版本 =="
python3 -c "import transformers, torch; print('transformers', transformers.__version__); print('torch', torch.__version__)"

echo "== 安装 transformers>=5.24（inkling2_loop 架构支持）=="
pip install --no-cache-dir "transformers==5.24.0" 2>&1 | tail -2

echo "== 安装 trl + peft（TRL SFTTrainer 单卡 LoRA）=="
pip install --no-cache-dir "trl>=0.30" "peft>=0.22" 2>&1 | tail -2

echo "== 验证 =="
python3 - <<'PYEOF'
import transformers, torch, trl, peft
from transformers.models.auto.configuration_auto import CONFIG_MAPPING
print("transformers", transformers.__version__, "| trl", trl.__version__, "| peft", peft.__version__)
print("inkling2_loop 识别:", "inkling2_loop" in CONFIG_MAPPING)
print("CUDA 可用:", torch.cuda.is_available())
assert "inkling2_loop" in CONFIG_MAPPING, "架构仍未被识别，transformers 版本不对"
print("ENV_OK")
PYEOF
