#!/bin/bash
# inkling_tunnel.sh — Mac→DGX SSH 隧道（本地 18014 → DGX 8014 vLLM）
# 供 Magpie provider "Inkling DGX" 使用（http://127.0.0.1:18014/v1）
# 由 LaunchAgent com.user.inkling-tunnel 保活；退出自动重连
set -u

ENV_FILE="/Users/a1-6/AI Shared/repo/spark-monitor/.env"
LOG=/tmp/inkling_tunnel.log

[ -f "$ENV_FILE" ] || { echo "缺 $ENV_FILE"; exit 1; }
set -a
. "$ENV_FILE"
set +a
[ -n "${SPARK_SSH_KEY_PATH:-}" ] && [ -f "$SPARK_SSH_KEY_PATH" ] || { echo "缺密钥文件 SPARK_SSH_KEY_PATH"; exit 1; }

# 已有健康隧道则退出（避免重复占用端口）
if curl -s -o /dev/null -w '' --max-time 3 http://127.0.0.1:18014/health 2>/dev/null; then
  echo "$(date '+%F %T') 隧道已健康，跳过"
  exit 0
fi

echo "$(date '+%F %T') 建立隧道 18014→8014"
exec ssh -i "$SPARK_SSH_KEY_PATH" \
  -p "$SPARK_SSH_PORT" \
  -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=15 \
  -o ServerAliveCountMax=3 \
  -o ConnectTimeout=15 \
  -o BatchMode=yes \
  -N -L 18014:127.0.0.1:8014 \
  "$SPARK_SSH_USER@$SPARK_SSH_HOST" >> "$LOG" 2>&1
