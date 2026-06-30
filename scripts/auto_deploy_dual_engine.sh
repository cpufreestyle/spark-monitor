#!/bin/bash
# 一键部署 vLLM + SGLang 到远程服务器
# 使用方法: bash auto_deploy_dual_engine.sh

set -e

SERVER="73.237.141.115"
SERVER_USER="root"
REMOTE_SCRIPT="/tmp/deploy_dual_engine.sh"

echo "=========================================="
echo "  一键部署双引擎 (vLLM + SGLang)"
echo "  目标服务器: $SERVER"
echo "=========================================="
echo ""

# ============ 检查 SSH 连接 ============
echo "[1/4] 检查 SSH 连接..."
if ! ssh -q -o ConnectTimeout=5 $SERVER_USER@$SERVER exit 2>/dev/null; then
    echo "❌ 无法连接到 $SERVER"
    echo "请确认:"
    echo "  1. SSH 密钥已配置"
    echo "  2. 服务器地址正确"
    echo "  3. 服务器在线"
    exit 1
fi
echo "✅ SSH 连接正常"
echo ""

# ============ 生成远程部署脚本 ============
echo "[2/4] 生成远程部署脚本..."

cat > /tmp/remote_deploy.sh << 'REMOTE_EOF'
#!/bin/bash
# 远程部署脚本 - 在服务器上执行

set -e
LOG_DIR="$HOME/dual_engine_logs"
mkdir -p "$LOG_DIR"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_DIR/deploy.log"
}

log "=== 开始部署双引擎 ==="

# ============ 检查依赖 ============
log "[1/6] 检查依赖..."

if ! command -v python3 &> /dev/null; then
    log "❌ Python3 未安装"
    exit 1
fi

if ! command -v nvidia-smi &> /dev/null; then
    log "❌ NVIDIA GPU 未检测到"
    exit 1
fi

python3 --version
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader

# ============ 安装/更新 vLLM ============
log "[2/6] 检查 vLLM..."
if ! command -v vllm &> /dev/null; then
    log "安装 vLLM..."
    pip install vllm
else
    VLLM_VERSION=$(pip show vllm | grep Version | awk '{print $2}')
    log "✅ vLLM 已安装 (版本: $VLLM_VERSION)"
fi

# ============ 安装 SGLang ============
log "[3/6] 检查 SGLang..."
if ! python3 -c "import sglang" 2>/dev/null; then
    log "安装 SGLang..."
    pip install "sglang[all]"
else
    log "✅ SGLang 已安装"
fi

# ============ 创建 vLLM 启动脚本 ============
log "[4/6] 创建 vLLM 启动脚本..."
cat > ~/start_vllm.sh << 'VLLM_EOF'
#!/bin/bash
log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1"
}

log "停止旧 vLLM 进程..."
pkill -f "vllm serve" || true
sleep 3

log "启动 vLLM (端口 4000)..."
nohup vllm serve Qwen3.6-27B \
  --host 0.0.0.0 \
  --port 4000 \
  --gpu-memory-utilization 0.95 \
  --max-model-len 32768 \
  --enable-prefix-caching \
  --enable-chunked-prefill \
  --max-num-seqs 256 \
  > ~/vllm.log 2>&1 &

VLLM_PID=$!
log "vLLM PID: $VLLM_PID"

log "等待 vLLM 就绪..."
for i in {1..60}; do
  if curl -s http://localhost:4000/v1/models > /dev/null 2>&1; then
    log "✅ vLLM 已就绪!"
    curl -s http://localhost:4000/v1/models | python3 -m json.tool
    exit 0
  fi
  printf "."
  sleep 2
done

log "❌ vLLM 启动超时"
exit 1
VLLM_EOF

chmod +x ~/start_vllm.sh

# ============ 创建 SGLang 启动脚本 ============
log "[5/6] 创建 SGLang 启动脚本..."
cat > ~/start_sglang.sh << 'SGLANG_EOF'
#!/bin/bash
log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1"
}

log "停止旧 SGLang 进程..."
pkill -f "sglang.launch_server" || true
sleep 3

log "启动 SGLang (端口 4001)..."
nohup python3 -m sglang.launch_server \
  --model-path Qwen3.6-27B \
  --host 0.0.0.0 \
  --port 4001 \
  --tp 1 \
  --context-length 32768 \
  --mem-fraction-static 0.95 \
  > ~/sglang.log 2>&1 &

SGLANG_PID=$!
log "SGLang PID: $SGLANG_PID"

log "等待 SGLang 就绪..."
for i in {1..60}; do
  if curl -s http://localhost:4001/v1/models > /dev/null 2>&1; then
    log "✅ SGLang 已就绪!"
    curl -s http://localhost:4001/v1/models | python3 -m json.tool
    exit 0
  fi
  printf "."
  sleep 2
done

log "❌ SGLang 启动超时"
exit 1
SGLANG_EOF

chmod +x ~/start_sglang.sh

# ============ 启动两个引擎 ============
log "[6/6] 启动两个引擎..."

# 启动 vLLM
log "启动 vLLM..."
bash ~/start_vllm.sh &

# 等待 vLLM 启动完成
wait

# 启动 SGLang
log "启动 SGLang..."
bash ~/start_sglang.sh &

# 等待 SGLang 启动完成
wait

# ============ 验证 ============
log "=== 验证部署 ==="
echo ""
echo "vLLM (端口 4000):"
curl -s http://localhost:4000/v1/models | python3 -m json.tool || echo "❌ vLLM 未响应"

echo ""
echo "SGLang (端口 4001):"
curl -s http://localhost:4001/v1/models | python3 -m json.tool || echo "❌ SGLang 未响应"

log "=== 部署完成 ==="
echo ""
echo "📄 日志位置:"
echo "  vLLM:   ~/vllm.log"
echo "  SGLang: ~/sglang.log"
echo "  部署:   $LOG_DIR/deploy.log"
echo ""
echo "🔧 管理命令:"
echo "  重启 vLLM:   bash ~/start_vllm.sh"
echo "  重启 SGLang: bash ~/start_sglang.sh"
echo "  查看 vLLM:   tail -f ~/vllm.log"
echo "  查看 SGLang: tail -f ~/sglang.log"
echo ""
REMOTE_EOF

echo "✅ 远程部署脚本已生成"
echo ""

# ============ 上传并执行 ============
echo "[3/4] 上传部署脚本到服务器..."
scp /tmp/remote_deploy.sh $SERVER_USER@$SERVER:$REMOTE_SCRIPT
echo "✅ 上传完成"
echo ""

echo "[4/4] 在服务器上执行部署（可能需要 5-10 分钟）..."
echo "=========================================="
ssh $SERVER_USER@$SERVER "bash $REMOTE_SCRIPT"
echo "=========================================="
echo ""

# ============ 验证部署 ============
echo "=== 验证部署结果 ==="
echo ""
echo "测试 vLLM (端口 4000)..."
if curl -s http://$SERVER:4000/v1/models | python3 -m json.tool 2>/dev/null; then
    echo "✅ vLLM 在线"
else
    echo "❌ vLLM 离线"
fi

echo ""
echo "测试 SGLang (端口 4001)..."
if curl -s http://$SERVER:4001/v1/models | python3 -m json.tool 2>/dev/null; then
    echo "✅ SGLang 在线"
else
    echo "❌ SGLang 离线"
fi

echo ""
echo "=========================================="
echo "  部署完成!"
echo "=========================================="
echo ""
echo "📊 下一步:"
echo "  1. 在本地运行性能测试:"
echo "     python3 ~/.qclaw/workspace/scripts/benchmark_vllm_vs_sglang.py"
echo ""
echo "  2. 切换引擎:"
echo "     bash ~/.qclaw/workspace/scripts/switch_codex_engine.sh"
echo ""
