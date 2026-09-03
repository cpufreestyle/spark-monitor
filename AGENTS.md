# AGENTS.md — Spark Monitor

## 项目概述

Spark Monitor 是一个 **GPU 推理服务器监控与模型管理平台**，通过 Web 面板远程管理 DGX 服务器上的大语言模型推理服务。支持 vLLM、SGLang、llama.cpp 三种推理后端，提供模型启停、引擎切换、系统状态监控等功能。

- **语言**: Python 3（纯后端），前端为内嵌 HTML
- **运行方式**: `python monitor.py`（端口 8888）/ `python engine_switcher.py`（端口 8889）
- **远程目标**: 通过 SSH (paramiko) 连接远程服务器执行 Docker/进程管理命令，支持多主机
- **多主机架构**: 主机列表定义在 `config/hosts.json`；主主机使用 `.env` 的 `SPARK_SSH_*` 凭据，其余主机按 `<credential_env>_*` 前缀读取凭据。GPU 采集按主机 `gpu` 字段选择 `nvidia-smi` / `rocm-smi`（AMD AI Max+ 395 等） / 无独显。模型配置条目用 `host` 字段归属主机，所有模型操作按所属主机路由
- **凭据管理**: 所有 SSH 凭据必须通过 `.env` 文件配置，禁止硬编码到代码中

---

## 模块边界与职责

### 核心模块

| 文件 | 职责 | 风险等级 |
|------|------|----------|
| `monitor.py` | 主服务：系统监控采集、模型管理 API、HTML 仪表盘 | **高** — 直接操控远程 Docker 容器和进程 |
| `engine_switcher.py` | 独立引擎切换 Web UI，管理 vLLM/SGLang 启停（凭据经 ssh_utils 从 `.env` 读取） | **高** — 启停推理容器 |
| `ssh_utils.py` | 共享模块：`.env` 加载、SSH 连接管理（重试/指数退避/熔断器）、告警钩子 | **高** — 所有远程操作的基础通道 |
| `config/models.json` | 模型注册表：定义可用模型、后端配置、启动/停止/状态检测命令 | **高** — 错误的命令可能导致容器泄漏或 OOM |

### 辅助脚本

| 文件 | 职责 |
|------|------|
| `scripts/` 目录 | 双引擎部署、监控、基准测试等运维脚本 |
| `install_*.py` / `install_*.sh` | SGLang / llama.cpp 安装脚本（一次性使用，凭据同样经 ssh_utils 读取） |
| `deploy_sglang_docker.sh` | SGLang Docker 部署脚本 |

### 配置文件

| 文件 | 用途 |
|------|------|
| `.env` | SSH 凭据、端口、路径等运行时配置 |
| `config/models.json` | 模型定义（ID、路径、后端、端口、Docker 命令） |
| `requirements.txt` | Python 依赖：paramiko, requests, pytest |

---

## 架构要点

1. **三引擎推理架构**: 每个模型可配置多个后端（vllm / sglang / llamacpp），通过 `default_backend` 和 `incompatible_backends` 控制兼容性
2. **SSH 远程执行**: 所有模型操作（启动/停止/状态检测）通过 paramiko SSH 到目标服务器执行 shell 命令
3. **后台线程采集**: `monitor.py` 使用后台线程每 3 秒采集系统状态（GPU、内存、磁盘），通过全局 `cache` + `cache_lock` 共享
4. **前端状态显示**: 前端通过轮询 API 获取模型实时状态，以视觉样式区分 running / starting / stopped
5. **内存安全机制**: 启动前检查 GPU 可用显存，超阈值拒绝启动；OOM 保护自动停止低优先级模型

---

## 关键约束与风险边界

- 所有 SSH 凭据必须通过 `.env` 管理（模板见 `.env.example`），禁止硬编码
- SSH 连接统一复用 `ssh_utils.get_ssh_client()`，不要在各脚本内自建连接逻辑
- 远程命令必须设置超时，防止阻塞采集线程
- 状态变更操作必须加锁（`models_lock` / `cache_lock`）
- 修改 `launch_cmd` / `stop_cmd` 前必须验证命令安全性，防止容器泄漏或 OOM
- 新增模型须设置 `gpu-memory-utilization`，端口不可冲突

---

## Agent 操作约定

### 启动与验证

```bash
# 启动主监控服务
python monitor.py

# 启动引擎切换面板
python engine_switcher.py

# 运行测试
pytest test_monitor.py
```

### 代码风格

- 中文注释，英文标识符
- 保持精简，避免冗余代码（项目有内存占用优化历史）
- SSH 连接管理统一走 `ssh_utils`（`get_ssh_client()` / `ssh_exec()`）
- 前端修改在 `monitor.py` 内的 HTML 字符串中完成

### 测试要求

- 修改核心逻辑后确保 `pytest test_monitor.py` 通过
- 新增 API 需补充对应测试用例

### 配置变更流程

1. 修改 `config/models.json` → 验证 JSON 格式合法
2. 确认端口无冲突、路径正确、显存参数合理
3. 重启 `monitor.py` 使配置生效
4. 通过面板验证模型状态检测正常
