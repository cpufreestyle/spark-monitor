#!/bin/bash
# 安装 Rust 编译器

set -e

echo "============================================================"
echo "  安装 Rust 编译器"
echo "============================================================"

# 安装 Rust（不需要 sudo）
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y

# 加载 Rust 环境
source "$HOME/.cargo/env"

echo ""
echo "✅ Rust 已安装"
rustc --version

echo ""
echo "============================================================"
echo "  重新安装 SGLang"
echo "============================================================"
source /home/nvdspk01/miniconda3/bin/activate base
source "$HOME/.cargo/env"

pip install 'sglang[all]'

echo ""
echo "✅ 安装完成！"
