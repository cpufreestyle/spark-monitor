#!/usr/bin/env python3
"""
自动安装 SGLang 到 Spark 服务器
"""

import paramiko
import time
import sys

# SSH 配置
SSH_HOST = "73.237.141.115"
SSH_PORT = 1919
SSH_USER = "nvdspk01"
SSH_PASS = "***REMOVED-LEAKED-PASSWORD***"

# 模型路径（需要根据实际情况修改）
MODEL_PATH = "/models/Qwen3.6-27B"  # ⚠️ 修改为实际模型路径

def ssh_exec(client, cmd, timeout=300, print_output=True):
    """执行 SSH 命令并返回输出"""
    print(f"\n[执行] {cmd}")
    stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    
    # 实时输出（对于长时间运行的命令）
    if timeout > 30:
        print("   （这可能需要几分钟，请耐心等待...）")
    
    output = stdout.read().decode("utf-8", errors="replace")
    error = stderr.read().decode("utf-8", errors="replace")
    
    if print_output and output:
        print(output)
    if error:
        print(f"[错误] {error}")
    
    return output, error


def main():
    print("=" * 60)
    print("  SGLang 自动安装脚本")
    print("=" * 60)
    print(f"  目标服务器: {SSH_HOST}:{SSH_PORT}")
    print(f"  用户: {SSH_USER}")
    print("=" * 60)
    
    try:
        # 1. 连接 SSH
        print("\n[1/5] 连接 SSH...")
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=SSH_HOST,
            port=SSH_PORT,
            username=SSH_USER,
            password=SSH_PASS,
            timeout=15,
            allow_agent=False,
            look_for_keys=False,
        )
        print("  ✅ SSH 连接成功")
        
        # 2. 检查 Python 环境
        print("\n[2/5] 检查 Python 环境...")
        output, _ = ssh_exec(client, "python3 --version && which python3")
        print(f"  Python: {output.strip()}")
        
        # 3. 创建虚拟环境
        print("\n[3/5] 创建虚拟环境...")
        output, error = ssh_exec(client, "python3 -m venv ~/sglang-venv 2>&1", timeout=60)
        if "exists" in error.lower() or "exists" in output.lower():
            print("  ✅ 虚拟环境已存在")
        else:
            print("  ✅ 虚拟环境已创建: ~/sglang-venv")
        
        # 4. 安装 SGLang
        print("\n[4/5] 安装 SGLang（这可能需要 5-15 分钟）...")
        print("  提示: 如果超时，可以手动运行:")
        print("    ~/sglang-venv/bin/pip install 'sglang[all]'")
        
        # 使用 nohup 后台安装，避免超时
        ssh_exec(client, 
            "nohup ~/sglang-venv/bin/pip install 'sglang[all]' > /tmp/sglang_install.log 2>&1 &",
            timeout=10
        )
        
        print("  ✅ 安装已启动（后台）")
        print("  查看安装进度: tail -f /tmp/sglang_install.log")
        
        # 等待安装完成（检查进程）
        print("\n  等待安装完成...")
        for i in range(60):  # 最多等待 10 分钟
            time.sleep(10)
            output, _ = ssh_exec(client, 
                "ps aux | grep 'pip install' | grep -v grep || echo 'DONE'",
                print_output=False
            )
            if "DONE" in output:
                print("  ✅ 安装完成！")
                break
            print(f"  ... 还在安装中 ({i*10}s)")
        
        # 5. 创建启动脚本
        print("\n[5/5] 创建启动脚本...")
        script_content = f"""#!/bin/bash
# SGLang 启动脚本
# 自动生成于 {time.strftime('%Y-%m-%d %H:%M:%S')}

# 激活虚拟环境
source ~/sglang-venv/bin/activate

export CUDA_VISIBLE_DEVICES=0
export SGLANG_LOG_LEVEL=info

# 模型路径
MODEL_PATH="{MODEL_PATH}"

# 检查模型路径是否存在
if [ ! -d "$MODEL_PATH" ]; then
    echo "错误: 模型路径不存在: $MODEL_PATH"
    echo "请修改 ~/start_sglang.sh 中的 MODEL_PATH"
    exit 1
fi

# 启动 SGLang 服务器
echo "启动 SGLang 服务器..."
echo "  模型: $MODEL_PATH"
echo "  端口: 4001"
echo "  日志: /tmp/sglang.log"
echo ""

python3 -m sglang.launch_server \\
    --model-path "$MODEL_PATH" \\
    --port 4001 \\
    --tp 1 \\
    --dtype float16 \\
    --mem-fraction-static 0.85 \\
    2>&1 | tee /tmp/sglang.log
"""
        
        # 写入启动脚本
        ssh_exec(client, f"cat > ~/start_sglang.sh << 'EOF'\n{script_content}\nEOF\n")
        ssh_exec(client, "chmod +x ~/start_sglang.sh")
        print("  ✅ 启动脚本已创建: ~/start_sglang.sh")
        
        # 6. 验证安装
        print("\n[验证] 检查 SGLang 是否安装成功...")
        output, error = ssh_exec(client, 
            "source ~/sglang-venv/bin/activate && python3 -c 'import sglang; print(\"SGLang version:\", sglang.__version__)' 2>&1"
        )
        if "version" in output:
            print(f"  ✅ SGLang 已安装: {output.strip()}")
        else:
            print(f"  ⚠️  验证失败: {error}")
        
        # 7. 更新本地配置
        print("\n[更新配置] 修改 models.json...")
        import json
        models_config = {
            "models": [
                {
                    "id": "vllm",
                    "name": "vLLM",
                    "port": 4000,
                    "host": "73.237.141.115",
                    "launch_cmd": "bash ~/start_vllm.sh",
                    "stop_cmd": "pkill -f 'vllm.entrypoints.openai'",
                    "status": "stopped",
                    "description": "高吞吐量推理引擎，适合批量处理"
                },
                {
                    "id": "sglang",
                    "name": "SGLang",
                    "port": 4001,
                    "host": "73.237.141.115",
                    "launch_cmd": "bash ~/start_sglang.sh",
                    "stop_cmd": "pkill -f 'sglang.launch_server'",
                    "status": "stopped",
                    "description": "RadixAttention 缓存，多轮对话快 2-10x"
                }
            ],
            "default_model": "vllm"
        }
        
        with open("/Users/a1-6/.qclaw/workspace/spark-monitor/config/models.json", "w") as f:
            json.dump(models_config, f, indent=2, ensure_ascii=False)
        print("  ✅ 本地配置已更新")
        
        print("\n" + "=" * 60)
        print("  ✅ 安装完成！")
        print("=" * 60)
        print("\n下一步:")
        print("1. 访问引擎切换面板: <INTERNAL_URL_REMOVED>")
        print("2. 点击 SGLang 的 '启动' 按钮")
        print("3. 如果启动失败，检查:")
        print(f"   - 模型路径是否正确: {MODEL_PATH}")
        print("   - 修改 ~/start_sglang.sh 中的 MODEL_PATH")
        print("\n查看服务器日志:")
        print("  ssh -p 1919 nvdspk01@73.237.141.115")
        print("  tail -f /tmp/sglang.log")
        print("=" * 60)
        
        client.close()
        
    except Exception as e:
        print(f"\n❌ 错误: {e}")
        print("\n请手动执行:")
        print("1. SSH 到服务器: ssh -p 1919 nvdspk01@73.237.141.115")
        print("2. 创建虚拟环境: python3 -m venv ~/sglang-venv")
        print("3. 安装 SGLang: ~/sglang-venv/bin/pip install 'sglang[all]'")
        print("4. 创建启动脚本: 参考 SGLANG_INSTALL_GUIDE.md")
        sys.exit(1)


if __name__ == "__main__":
    main()
