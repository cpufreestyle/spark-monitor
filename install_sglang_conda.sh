#!/bin/bash
# 在 Conda 环境中安装 SGLang

set -e

echo "============================================================"
echo "  在 Conda 环境中安装 SGLang"
echo "============================================================"

# 激活 Conda 环境（base）
source /home/nvdspk01/miniconda3/bin/activate base

echo ""
echo "=== 检查 Python 版本 ==="
python --version

echo ""
echo "=== 安装 SGLang ==="
pip install 'sglang[all]' --index-url https://download.pytorch.org/whl/cu121 || \
pip install sglang flashinfer

echo ""
echo "=== 验证安装 ==="
python -c "import sglang; print('✅ SGLang version:', sglang.__version__)" || \
echo "❌ 验证失败"

echo ""
echo "=== 创建启动脚本 ==="
cat > ~/start_sglang_conda.sh << 'SCRIPT'
#!/bin/bash
source /home/nvdspk01/miniconda3/bin/activate base
export CUDA_VISIBLE_DEVICES=0
export SGLANG_LOG_LEVEL=info
MODEL_PATH="/home/nvdspk01/.cache/huggingface/hub/models--AEON-7--Qwen3.6-27B-AEON-Ultimate-Uncensored-Multimodal-NVFP4-MTP-XS"
python -m sglang.launch_server \
    --model-path "$MODEL_PATH" \
    --port 4001 \
    --tp 1 \
    --dtype float16 \
    --mem-fraction-static 0.85 \
    2>&1 | tee /tmp/sglang.log
SCRIPT

chmod +x ~/start_sglang_conda.sh

echo "✅ 启动脚本已创建: ~/start_sglang_conda.sh"
echo ""
echo "启动 SGLang: bash ~/start_sglang_conda.sh"
echo "============================================================"

