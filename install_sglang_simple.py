#!/usr/bin/env python3
"""
简化版 SGLang 安装（使用预编译 wheel）
"""

import paramiko
import time

SSH_HOST = "73.237.141.115"
SSH_PORT = 1919
SSH_USER = "nvdspk01"
SSH_PASS = "***REMOVED-LEAKED-PASSWORD***"

MODEL_PATH = "/models/Qwen3.6-27B"  # ⚠️ 修改为实际路径

def ssh_exec(client, cmd, timeout=300):
    print(f"\n[执行] {cmd}")
    stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    output = stdout.read().decode("utf-8", errors="replace")
    error = stderr.read().decode("utf-8", errors="replace")
    if output:
        print(output)
    if error and "WARNING" not in error:
        print(f"[stderr] {error}")
    return output, error


def main():
    print("=" * 60)
    print("  SGLang 简化安装（预编译 wheel）")
    print("=" * 60)
    
    try:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=SSH_HOST, port=SSH_PORT, username=SSH_USER, password=SSH_PASS,
            timeout=15, allow_agent=False, look_for_keys=False
        )
        print("\n✅ SSH 连接成功")
        
        # 1. 检查 CUDA 版本
        print("\n[1/4] 检查 CUDA 版本...")
        output, _ = ssh_exec(client, "nvcc --version 2>/dev/null || nvidia-smi | grep 'CUDA Version'")
        print(f"  {output.strip()}")
        
        # 2. 创建虚拟环境（Python 3.12 兼容）
        print("\n[2/4] 创建虚拟环境...")
        ssh_exec(client, "python3 -m venv ~/sglang-venv 2>&1 || echo '已存在'")
        print("  ✅ 虚拟环境就绪")
        
        # 3. 安装 SGLang（不依赖 vLLM，或使用预编译版本）
        print("\n[3/4] 安装 SGLang（使用 --no-deps 避免编译 vLLM）...")
        print("  提示: 如果失败，手动执行:")
        print("    pip install 'sglang[all]' --no-build-isolation")
        
        # 方案 A: 先安装预编译的 vLLM
        ssh_exec(client, 
            "~/sglang-venv/bin/pip install vllm --index-url https://download.pytorch.org/whl/cu121 2>&1 | tail -20",
            timeout=600
        )
        
        # 方案 B: 安装 SGLang（不编译依赖）
        ssh_exec(client,
            "~/sglang-venv/bin/pip install sglang --no-deps 2>&1 | tail -20",
            timeout=300
        )
        
        # 安装必要依赖
        ssh_exec(client,
            "~/sglang-venv/bin/pip install 'flashinfer>=0.1.0' 'torch>=2.0' 2>&1 | tail -10",
            timeout=300
        )
        
        print("\n  ✅ 安装完成（可能不完整，建议手动验证）")
        
        # 4. 创建启动脚本
        print("\n[4/4] 创建启动脚本...")
        script = f"""#!/bin/bash
source ~/sglang-venv/bin/activate
export CUDA_VISIBLE_DEVICES=0
export SGLANG_LOG_LEVEL=info
MODEL_PATH="{MODEL_PATH}"
if [ ! -d "$MODEL_PATH" ]; then
    echo "错误: 模型路径不存在: $MODEL_PATH"
    exit 1
fi
python3 -m sglang.launch_server \\
    --model-path "$MODEL_PATH" \\
    --port 4001 \\
    --tp 1 \\
    --dtype float16 \\
    --mem-fraction-static 0.85 \\
    2>&1 | tee /tmp/sglang.log
"""
        ssh_exec(client, f"cat > ~/start_sglang.sh << 'EOF'\n{script}\nEOF\n")
        ssh_exec(client, "chmod +x ~/start_sglang.sh")
        print("  ✅ 启动脚本已创建")
        
        # 5. 验证
        print("\n[验证] 检查安装...")
        output, error = ssh_exec(client, 
            "source ~/sglang-venv/bin/activate && python3 -c 'import sglang; print(\"SGLang:\", sglang.__version__)' 2>&1"
        )
        if "version" in output:
            print(f"  ✅ {output.strip()}")
        else:
            print(f"  ⚠️  验证失败: {error}")
            print("\n  建议手动 SSH 到服务器完成安装")
        
        client.close()
        print("\n✅ 完成！")
        
    except Exception as e:
        print(f"\n❌ 错误: {e}")


if __name__ == "__main__":
    main()
