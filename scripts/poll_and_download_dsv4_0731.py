#!/usr/bin/env python3
"""轮询 SSH 连接，恢复后自动替换下载 DeepSeek-V4-Flash-0731"""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from monitor import ssh_exec, SSH_HOST, SSH_PORT

LOG = "/tmp/poll_ssh_dsv4.log"

def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")

log(f"开始轮询 SSH {SSH_HOST}:{SSH_PORT} (每30秒)...")

# === 轮询等待 SSH 恢复 ===
while True:
    try:
        out = ssh_exec("echo SSH_OK", timeout=10)
        if "SSH_OK" in out:
            log("SSH 已恢复！开始执行任务...")
            break
    except Exception as e:
        pass
    log("SSH 未响应，30秒后重试...")
    time.sleep(30)

# === 任务1: 删除旧版 ===
log("[1/3] 删除旧版 DeepSeek-V4-Flash-GGUF...")
try:
    out = ssh_exec("rm -rf /home/nvdspk01/models/DeepSeek-V4-Flash-GGUF && echo OLD_REMOVED", timeout=60)
    log(f"  结果: {out.strip()}")
except Exception as e:
    log(f"  删除失败: {e}")

# === 任务2: 部署下载脚本并启动 ===
log("[2/3] 部署 0731 新版下载脚本...")
download_script = r'''#!/bin/bash
DIR=/home/nvdspk01/models/DeepSeek-V4-Flash-0731-GGUF/UD-IQ3_XXS
BASE=https://huggingface.co/unsloth/DeepSeek-V4-Flash-0731-GGUF/resolve/main/UD-IQ3_XXS
mkdir -p $DIR
echo "[$(date +%H:%M:%S)] Starting DeepSeek-V4-Flash-0731 GGUF download (UD-IQ3_XXS ~104GB)..."
for i in 1 2 3 4; do
    FILE="DeepSeek-V4-Flash-0731-UD-IQ3_XXS-0000${i}-of-00004.gguf"
    echo "[$(date +%H:%M:%S)] Downloading shard $i/4: $FILE"
    wget -c -q --show-progress -O "$DIR/$FILE" "$BASE/$FILE"
    if [ $? -eq 0 ]; then
        echo "[$(date +%H:%M:%S)] Shard $i done!"
    else
        echo "[$(date +%H:%M:%S)] ERROR on shard $i, retrying in 10s..."
        sleep 10
        wget -c -q --show-progress -O "$DIR/$FILE" "$BASE/$FILE"
    fi
done
echo "ALL_DOWNLOAD_COMPLETE"
'''

try:
    # 写入脚本
    escaped = download_script.replace("'", "'\\''")
    ssh_exec(f"mkdir -p /home/nvdspk01/models/DeepSeek-V4-Flash-0731-GGUF/UD-IQ3_XXS", timeout=10)
    ssh_exec(f"cat > /home/nvdspk01/download_dsv4_0731.sh << 'SCRIPT'\n{download_script}SCRIPT", timeout=10)
    ssh_exec("chmod +x /home/nvdspk01/download_dsv4_0731.sh", timeout=5)
    # setsid 启动，完全脱离 SSH
    ssh_exec("setsid /home/nvdspk01/download_dsv4_0731.sh > /tmp/download_dsv4_0731.log 2>&1 &", timeout=10)
    time.sleep(3)
    # 验证
    out = ssh_exec("ps aux | grep download_dsv4_0731 | grep -v grep | wc -l", timeout=5)
    if int(out.strip()) > 0:
        log("  下载进程已启动 ✓")
    else:
        log("  警告: 未检测到下载进程，重试...")
        ssh_exec("setsid /home/nvdspk01/download_dsv4_0731.sh > /tmp/download_dsv4_0731.log 2>&1 &", timeout=10)
except Exception as e:
    log(f"  部署失败: {e}")

# === 任务3: 验证 ===
log("[3/3] 验证下载状态...")
time.sleep(5)
try:
    out = ssh_exec("ls -lh /home/nvdspk01/models/DeepSeek-V4-Flash-0731-GGUF/UD-IQ3_XXS/ 2>/dev/null; echo '---'; tail -3 /tmp/download_dsv4_0731.log 2>/dev/null", timeout=10)
    log(f"  {out.strip()}")
except Exception as e:
    log(f"  验证失败: {e}")

log("全部任务完成！下载在后台继续（预计 5-6 小时）。")
