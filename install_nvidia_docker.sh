#!/bin/bash
# 安装 NVIDIA Container Toolkit

echo "=== 1. 添加 NVIDIA 仓库 ==="
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit.gpg

curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
    sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit.gpg] https://#g' | \
    sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list

echo "=== 2. 更新并安装 ==="
sudo apt update
sudo apt install -y nvidia-container-toolkit

echo "=== 3. 配置 Docker ==="
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker

echo "=== 4. 验证 ==="
docker run --rm --gpus all nvidia/cuda:11.0-base nvidia-smi

echo "✅ 完成！"
