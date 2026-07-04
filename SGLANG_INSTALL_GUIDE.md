# SGLang 安装指南

## 🔧 问题诊断

Spark 服务器 (73.237.141.115) 上：
- ❌ **SGLang 未安装**
- ❌ **启动脚本 `~/start_sglang.sh` 不存在**
- ✅ 端口 4001 未被占用
- ⚠️  Python 环境是 externally-managed（需要用虚拟环境或 --break-system-packages）

---

## 🚀 安装步骤（在服务器上执行）

### 步骤 1：SSH 到服务器

```bash
ssh -p 1919 nvdspk01@73.237.141.115
```

### 步骤 2：创建虚拟环境（推荐）

```bash
# 创建虚拟环境
python3 -m venv ~/sglang-venv

# 激活虚拟环境
source ~/sglang-venv/bin/activate

# 安装 SGLang（这需要 5-10 分钟）
pip install 'sglang[all]'
```

### 步骤 3：创建启动脚本

创建文件 `~/start_sglang.sh`：

```bash
#!/bin/bash
# SGLang 启动脚本

# 激活虚拟环境
source ~/sglang-venv/bin/activate

export CUDA_VISIBLE_DEVICES=0
export SGLANG_LOG_LEVEL=info

# ⚠️ 修改为你实际的模型路径
MODEL_PATH="/path/to/your/model"

# 启动 SGLang 服务器
python3 -m sglang.launch_server \
    --model-path "$MODEL_PATH" \
    --port 4001 \
    --tp 1 \
    --dtype float16 \
    --mem-fraction-static 0.85 \
    2>&1 | tee /tmp/sglang.log
```

设置权限：
```bash
chmod +x ~/start_sglang.sh
```

### 步骤 4：修改引擎配置

在本地修改 `~/.qclaw/workspace/spark-monitor/config/models.json`：

```json
{
  "models": [
    {
      "id": "vllm",
      "name": "vLLM",
      "port": 4000,
      "host": "73.237.141.115",
      "launch_cmd": "bash ~/start_vllm.sh",
      "stop_cmd": "pkill -f 'vllm.entrypoints.openai'",
      "status": "stopped"
    },
    {
      "id": "sglang",
      "name": "SGLang",
      "port": 4001,
      "host": "73.237.141.115",
      "launch_cmd": "source ~/sglang-venv/bin/activate && bash ~/start_sglang.sh",
      "stop_cmd": "pkill -f 'sglang.launch_server'",
      "status": "stopped"
    }
  ],
  "default_model": "vllm"
}
```

---

## ⚡ 快速方案（不推荐，可能破坏系统 Python）

如果你不想用虚拟环境，可以用 `--break-system-packages`：

```bash
ssh -p 1919 nvdspk01@73.237.141.115
pip3 install --break-system-packages 'sglang[all]'
```

---

## ✅ 验证安装

安装完成后，在服务器上执行：

```bash
# 验证 SGLang 是否安装成功
python3 -c "import sglang; print('SGLang version:', sglang.__version__)"

# 手动启动 SGLang 测试
bash ~/start_sglang.sh

# 在另一个终端检查端口
netstat -tlnp | grep 4001
```

---

## 📝 当前状态

| 组件 | 状态 | 说明 |
|------|------|------|
| **vLLM** | ✅ 已安装 | 端口 4000 |
| **SGLang** | ❌ 未安装 | 需要按照上述步骤安装 |
| **引擎切换面板** | ✅ 运行中 | <INTERNAL_URL_REMOVED> |
| **主监控面板** | ✅ 运行中 | <INTERNAL_URL_REMOVED> |

---

## 🎯 下一步

1. **SSH 到服务器并安装 SGLang**（按照上述步骤）
2. **创建启动脚本** `~/start_sglang.sh`
3. **修改模型路径**（在启动脚本中）
4. **在引擎切换面板测试启动** (<INTERNAL_URL_REMOVED>
