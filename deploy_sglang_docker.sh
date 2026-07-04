#!/bin/bash
# SGLang Docker 部署脚本
# 自动生成于 2026-07-01

set -e

echo "============================================================"
echo "  SGLang Docker 部署"
echo "============================================================"

# 配置
MODEL_NAME="AEON-7/Qwen3.6-27B-AEON-Ultimate-Uncensored-Multimodal-NVFP4-MTP-XS"
MODEL_PATH="/home/nvdspk01/.cache/huggingface/hub/models--AEON-7--Qwen3.6-27B-AEON-Ultimate-Uncensored-Multimodal-NVFP4-MTP-XS"
DOCKER_PORT=4001
CONTAINER_NAME="sglang-server"

# 检查 Docker
if ! command -v docker &> /dev/null; then
    echo "❌ Docker 未安装"
    exit 1
fi

# 检查 NVIDIA Container Toolkit
if ! docker run --rm --gpus all nvidia/cuda:11.0-base nvidia-smi &> /dev/null; then
    echo "❌ NVIDIA Container Toolkit 未配置"
    echo "请先运行: bash install_nvidia_docker.sh"
    exit 1
fi

# 拉取镜像
echo ""
echo "=== 拉取 SGLang Docker 镜像 ==="
docker pull sglang/server:latest

# 停止旧容器
echo ""
echo "=== 停止旧容器 ==="
docker stop $CONTAINER_NAME 2>/dev/null || true
docker rm $CONTAINER_NAME 2>/dev/null || true

# 启动新容器
echo ""
echo "=== 启动 SGLang 容器 ==="
docker run -d \
    --name $CONTAINER_NAME \
    --gpus all \
    --shm-size 16g \
    -v "$MODEL_PATH":/models/$MODEL_NAME \
    -p $DOCKER_PORT:4001 \
    sglang/server:latest \
    python3 -m sglang.launch_server \
        --model-path /models/$MODEL_NAME \
        --port 4001 \
        --tp 1 \
        --dtype float16 \
        --mem-fraction-static 0.85

echo ""
echo "============================================================"
echo "  ✅ SGLang 容器已启动"
echo "============================================================"
echo "  容器名称: $CONTAINER_NAME"
echo "  端口: $DOCKER_PORT (映射到容器内的 4001)"
echo "  模型: $MODEL_NAME"
echo "============================================================"
echo ""
echo "查看日志: docker logs -f $CONTAINER_NAME"
echo "停止容器: docker stop $CONTAINER_NAME"
echo "重启容器: docker restart $CONTAINER_NAME"
echo ""
echo "测试 API:"
echo "  curl <INTERNAL_URL_REMOVED>"
echo "============================================================"
