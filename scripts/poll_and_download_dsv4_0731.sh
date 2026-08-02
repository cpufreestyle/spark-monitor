#!/bin/bash
# 轮询 SSH 连接，恢复后自动替换下载 DeepSeek-V4-Flash-0731
HOST="73.237.141.115"
PORT=1919
USER="nvdspk01"
LOG="/tmp/poll_ssh_dsv4.log"

echo "[$(date)] 开始轮询 SSH $HOST:$PORT (每30秒)..." | tee "$LOG"

while true; do
    # 尝试 SSH 连接（10秒超时）
    ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no -o BatchMode=yes -p $PORT $USER@$HOST "echo SSH_OK" 2>/dev/null | grep -q "SSH_OK"
    if [ $? -eq 0 ]; then
        echo "[$(date)] SSH 已恢复！开始执行任务..." | tee -a "$LOG"
        break
    fi
    echo "[$(date)] SSH 未响应，30秒后重试..." | tee -a "$LOG"
    sleep 30
done

# === 任务1: 删除旧版 ===
echo "[$(date)] [1/3] 删除旧版 DeepSeek-V4-Flash-GGUF..." | tee -a "$LOG"
ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no -p $PORT $USER@$HOST \
    "rm -rf /home/nvdspk01/models/DeepSeek-V4-Flash-GGUF && echo OLD_REMOVED" 2>&1 | tee -a "$LOG"

# === 任务2: 创建下载脚本并启动 ===
echo "[$(date)] [2/3] 部署 0731 新版下载脚本..." | tee -a "$LOG"
ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no -p $PORT $USER@$HOST bash -s 2>&1 <<'REMOTE' | tee -a "$LOG"
DIR=/home/nvdspk01/models/DeepSeek-V4-Flash-0731-GGUF/UD-IQ3_XXS
mkdir -p $DIR

cat > /home/nvdspk01/download_dsv4_0731.sh << 'SCRIPT'
#!/bin/bash
DIR=/home/nvdspk01/models/DeepSeek-V4-Flash-0731-GGUF/UD-IQ3_XXS
BASE=https://huggingface.co/unsloth/DeepSeek-V4-Flash-0731-GGUF/resolve/main/UD-IQ3_XXS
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
SCRIPT

chmod +x /home/nvdspk01/download_dsv4_0731.sh
# 用 setsid 完全脱离 SSH 会话
setsid /home/nvdspk01/download_dsv4_0731.sh > /tmp/download_dsv4_0731.log 2>&1 &
echo "Download PID: $!"
sleep 2
# 验证进程在运行
ps aux | grep "download_dsv4_0731" | grep -v grep && echo "DOWNLOAD_STARTED" || echo "DOWNLOAD_FAILED"
REMOTE

# === 任务3: 验证 ===
echo "[$(date)] [3/3] 验证下载状态..." | tee -a "$LOG"
sleep 5
ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no -p $PORT $USER@$HOST \
    "ls -lh /home/nvdspk01/models/DeepSeek-V4-Flash-0731-GGUF/UD-IQ3_XXS/ 2>/dev/null; echo '---'; tail -3 /tmp/download_dsv4_0731.log 2>/dev/null" 2>&1 | tee -a "$LOG"

echo "[$(date)] 全部任务完成！下载在后台继续。" | tee -a "$LOG"
