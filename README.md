# NVIDIA DGX Spark 监控服务 + 双引擎管理

> 集成了 **GPU 监控** 和 **双推理引擎管理**（vLLM + SGLang），让你可以实时监控 Spark 服务器，并灵活切换推理引擎以优化性能。

---

## 🎯 核心功能

### 1. GPU/CPU 监控
- ✅ 实时监控 GPU/CPU/内存/温度
- ✅ 模型管理（启动/停止/查看状态）
- ✅ Web 仪表盘（http://localhost:8888）
- ✅ 自动刷新（3 秒间隔）

### 2. 双推理引擎支持 🆕
- ✅ **vLLM** (端口 4000) - 高吞吐量，稳定
- ✅ **SGLang** (端口 4001) - RadixAttention 缓存，快 2-10x
- ✅ 一键切换（CC Switch 插件）
- ✅ 自动化部署
- ✅ 实时监控
- ✅ 性能对比

---

## 📦 快速开始

### 安装

```bash
# 克隆仓库
git clone https://gitee.com/cpufreestyle/spark-monitor.git
cd spark-monitor

# 安装依赖
pip install -r requirements.txt

# 配置 SSH 连接（编辑 monitor.py）
# 修改 SSH_HOST, SSH_USER, SSH_PASS
```

### 启动监控服务

```bash
# 启动 GPU 监控仪表盘
python3 monitor.py

# 访问 Web 界面
open <INTERNAL_URL_REMOVED>
```

### 部署双引擎

```bash
# 一键部署 vLLM + SGLang 到 Spark 服务器
bash scripts/auto_deploy_dual_engine.sh

# 设置 CC Switch（一键切换引擎）
python3 scripts/setup_ccswitch_dual_engine.py

# 启动双引擎监控
python3 scripts/monitor_dual_engine.py

# 性能对比测试
python3 scripts/benchmark_vllm_vs_sglang.py
```

---

## 🚀 双引擎支持详解

### 为什么需要双引擎？

| 引擎 | 优势 | 适合场景 |
|------|------|----------|
| **vLLM** (端口 4000) | 高吞吐量、稳定 | 批量处理、高并发 |
| **SGLang** (端口 4001) | RadixAttention 缓存、快 2-10x | 多轮对话、长提示词 |

### 使用建议

**日常 coding（Codex CLI/App）→ 用 SGLang**
- 多轮对话多（SOUL.md + AGENTS.md + 对话历史）
- 长提示词多（系统提示词 + 项目上下文）
- 需要低延迟（实时反馈）

**批量处理（数据分析、文档生成）→ 用 vLLM**
- 高吞吐量
- 并发处理好
- 稳定（长时间运行）

### 核心脚本

| 脚本 | 功能 |
|------|------|
| `scripts/auto_deploy_dual_engine.sh` | 一键部署双引擎到服务器 |
| `scripts/setup_ccswitch_dual_engine.py` | CC Switch 插件（一键切换） |
| `scripts/monitor_dual_engine.py` | 实时监控两个引擎状态 |
| `scripts/benchmark_vllm_vs_sglang.py` | 性能对比测试 |
| `scripts/dual_engine_manager.sh` | 总控管理菜单 |

详细文档：[docs/DUAL_ENGINE_GUIDE.md](docs/DUAL_ENGINE_GUIDE.md)

---

## 📊 GPU 监控仪表盘

### 功能

- **实时状态**：GPU 使用率、温度、内存
- **模型管理**：启动/停止 vLLM、SGLang、其他模型
- **Web 界面**：http://localhost:8888
- **自动刷新**：3 秒间隔

### 使用方法

```bash
# 启动监控
python3 monitor.py

# 在浏览器中打开
open <INTERNAL_URL_REMOVED>
```

### 配置

编辑 `monitor.py`：
```python
SSH_HOST = "73.237.141.115"  # Spark 服务器地址
SSH_PORT = 22
SSH_USER = "root"
SSH_PASS = "your_password"

# 模型配置
MODELS_CONFIG = {
    "vLLM": {"port": 4000, "start_cmd": "bash ~/start_vllm.sh"},
    "SGLang": {"port": 4001, "start_cmd": "bash ~/start_sglang.sh"},
}
```

---

## 🔧 配置示例

### vLLM（端口 4000）

在 Spark 服务器上运行：
```bash
vllm serve Qwen3.6-27B \
  --host 0.0.0.0 \
  --port 4000 \
  --enable-prefix-caching \
  --max-model-len 32768
```

### SGLang（端口 4001）

在 Spark 服务器上运行：
```bash
python3 -m sglang.launch_server \
  --model-path Qwen3.6-27B \
  --host 0.0.0.0 \
  --port 4001 \
  --context-length 32768
```

### Codex 配置

**使用 vLLM：**
```toml
# ~/.codex/config.toml
model_provider = "custom"
model = "Qwen3.6-27B"
base_url = "http://73.237.141.115:4000/v1"
wire_api = "responses"
```

**使用 SGLang：**
```toml
model_provider = "custom"
model = "Qwen3.6-27B"
base_url = "http://73.237.141.115:4001/v1"
wire_api = "responses"
```

---

## 📁 目录结构

```
spark-monitor/
├── monitor.py              # GPU 监控服务
├── models.json             # 模型配置
├── README.md               # 本文件
├── scripts/                # 双引擎管理脚本
│   ├── auto_deploy_dual_engine.sh
│   ├── setup_ccswitch_dual_engine.py
│   ├── monitor_dual_engine.py
│   ├── benchmark_vllm_vs_sglang.py
│   └── dual_engine_manager.sh
└── docs/                   # 文档
    └── DUAL_ENGINE_GUIDE.md
```

---

## 🐛 故障排除

### 问题 1: 无法连接 Spark 服务器

**解决：**
1. 检查 `monitor.py` 中的 SSH 配置
2. 测试 SSH 连接：`ssh root@73.237.141.115`
3. 检查防火墙设置

### 问题 2: 双引擎启动失败

**解决：**
1. 查看日志：`tail -f ~/vllm.log` 或 `~/sglang.log`
2. 检查端口占用：`lsof -i :4000`、`:4001`
3. 重新部署：`bash scripts/auto_deploy_dual_engine.sh`

### 问题 3: CC Switch 切换不生效

**解决：**
1. 完全退出 Codex App (⌘Q)
2. 重新打开
3. 检查配置：`cat ~/.codex/config.toml | grep base_url`

---

## 📋 系统要求

### 本地（监控端）
- **OS**: macOS / Windows / Linux
- **Python**: 3.7+
- **依赖**: paramiko, requests

### Spark 服务器（推理端）
- **GPU**: NVIDIA GPU (16GB+ VRAM)
- **内存**: 32GB+
- **Python**: 3.8+
- **CUDA**: 11.8+
- **推理引擎**: vLLM, SGLang

---

## 🔗 相关链接

- 仓库：https://gitee.com/cpufreestyle/spark-monitor
- 问题反馈：https://gitee.com/cpufreestyle/spark-monitor/issues
- vLLM 官网：https://vllm.ai
- SGLang 官网：https://sgl-project.github.io

---

## 📝 更新日志

### v1.3.0 (2026-07-01) - 双引擎支持
- ✅ 添加 vLLM + SGLang 双引擎支持
- ✅ 添加自动化部署脚本
- ✅ 添加 CC Switch 插件
- ✅ 添加实时监控面板
- ✅ 添加性能对比测试

### v1.0.0 (2026-06-30) - 初始版本
- ✅ GPU/CPU 监控
- ✅ Web 仪表盘
- ✅ 模型管理

---

## 📄 许可证

MIT License

---

## 🙏 致谢

- **vLLM 团队**（UC Berkeley）- 高性能推理引擎
- **SGLang 团队**（LMSYS）- RadixAttention 创新
- **NVIDIA** - DGX Spark 硬件支持

---

**最后更新**: 2026-07-01
