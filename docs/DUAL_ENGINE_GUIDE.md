# vLLM + SGLang 双引擎部署指南

## 🎯 概述

这套方案让你在 **vLLM** 和 **SGLang** 之间随时切换，兼顾性能和灵活性。

- **vLLM** (端口 4000): 高吞吐量，稳定，社区支持好
- **SGLang** (端口 4001): 更快的缓存，更好的 Agent 支持

---

## 📦 安装的工具

### 1. 自动化部署
- **脚本**: `auto_deploy_dual_engine.sh`
- **功能**: 一键在服务器上安装并启动两个引擎
- **使用**: `bash auto_deploy_dual_engine.sh`

### 2. CC Switch 插件
- **脚本**: `setup_ccswitch_dual_engine.py`
- **功能**: 在 CC Switch 中添加两个 provider，一键切换
- **使用**: 
  - 设置: `python3 setup_ccswitch_dual_engine.py`
  - 切换到 vLLM: `python3 setup_ccswitch_dual_engine.py vllm`
  - 切换到 SGLang: `python3 setup_ccswitch_dual_engine.py sglang`

### 3. 实时监控
- **脚本**: `monitor_dual_engine.py`
- **功能**: 实时显示两个引擎的状态、延迟、GPU 使用率
- **使用**: `python3 monitor_dual_engine.py --interval 5`

### 4. 性能对比
- **脚本**: `benchmark_vllm_vs_sglang.py`
- **功能**: 对比两个引擎的延迟、缓存加速比
- **使用**: `python3 benchmark_vllm_vs_sglang.py`

### 5. 总控菜单
- **脚本**: `dual_engine_manager.sh`
- **功能**: 集成所有工具的图形化菜单
- **使用**: `bash dual_engine_manager.sh`

---

## 🚀 快速开始

### 步骤 1: 一键部署（在服务器上）

```bash
bash ~/.qclaw/workspace/scripts/auto_deploy_dual_engine.sh
```

这会：
1. SSH 到 `73.237.141.115`
2. 安装 vLLM 和 SGLang（如果未安装）
3. 创建启动脚本 (`~/start_vllm.sh`, `~/start_sglang.sh`)
4. 启动两个引擎
5. 验证部署

**预计时间**: 5-10 分钟（取决于网络和服务器性能）

---

### 步骤 2: 设置 CC Switch 插件（在本地 Mac）

```bash
python3 ~/.qclaw/workspace/scripts/setup_ccswitch_dual_engine.py
```

这会：
1. 在 CC Switch 数据库中创建两个 provider
   - `vLLM (Local)` → 端口 4000
   - `SGLang (Local)` → 端口 4001
2. 你可以在 CC Switch GUI 中切换，或用命令行

---

### 步骤 3: 启动实时监控

```bash
python3 ~/.qclaw/workspace/scripts/monitor_dual_engine.py
```

这会显示：
- 两个引擎的在线状态
- API 延迟
- 可用模型
- 推荐操作

按 `Ctrl+C` 退出。

---

### 步骤 4: 性能对比测试

```bash
python3 ~/.qclaw/workspace/scripts/benchmark_vllm_vs_sglang.py
```

这会测试：
- 短提示词延迟
- 长提示词冷启动
- 长提示词热启动（缓存加速）
- 对比加速比

---

### 步骤 5: 在 Codex 中测试

1. 用 CC Switch 切换引擎（或运行 `python3 setup_ccswitch_dual_engine.py vllm|sglang`）
2. 重启 Codex App
3. 测试对话
4. 观察响应速度

---

## 🔧 日常使用

### 切换引擎

**方法 1: CC Switch GUI**
1. 打开 CC Switch
2. 选择 `vLLM (Local)` 或 `SGLang (Local)`
3. 点击 "设为当前"
4. 重启 Codex

**方法 2: 命令行**
```bash
python3 ~/.qclaw/workspace/scripts/setup_ccswitch_dual_engine.py vllm
# 或
python3 ~/.qclaw/workspace/scripts/setup_ccswitch_dual_engine.py sglang
```

**方法 3: 总控菜单**
```bash
bash ~/.qclaw/workspace/scripts/dual_engine_manager.sh
# 选择 "5. 快速切换引擎"
```

---

### 查看日志

**vLLM**:
```bash
ssh root@73.237.141.115 "tail -f ~/vllm.log"
```

**SGLang**:
```bash
ssh root@73.237.141.115 "tail -f ~/sglang.log"
```

---

### 重启引擎

**在服务器上**:
```bash
# 重启 vLLM
bash ~/start_vllm.sh

# 重启 SGLang
bash ~/start_sglang.sh
```

---

## 📊 性能对比

| 场景 | vLLM | SGLang | 推荐 |
|------|------|--------|------|
| **短提示词** | ~1s | ~1s | 平手 |
| **长提示词（首次）** | ~5s | ~5s | 平手 |
| **长提示词（缓存）** | ~0.5s | ~0.1s | **SGLang 更快** |
| **多轮对话** | 一般 | **快 2x** | **SGLang** |
| **高并发** | **更好** | 好 | **vLLM** |
| **函数调用** | 需配置 | 原生支持 | **SGLang** |

**结论**: 
- 日常使用 Codex: **SGLang**
- 批量处理/高并发: **vLLM**

---

## 🛠️ 故障排除

### 问题 1: 引擎离线

**症状**: 监控显示引擎离线

**解决**:
1. SSH 到服务器: `ssh root@73.237.141.115`
2. 查看日志: `tail -f ~/vllm.log` 或 `tail -f ~/sglang.log`
3. 重启引擎: `bash ~/start_vllm.sh` 或 `bash ~/start_sglang.sh`

---

### 问题 2: CC Switch 切换不生效

**症状**: 切换 provider 后，Codex 还是用旧引擎

**解决**:
1. 完全退出 Codex App (⌘Q)
2. 重新打开
3. 检查配置: `cat ~/.codex/config.toml | grep base_url`

---

### 问题 3: SGLang 启动失败

**症状**: `bash ~/start_sglang.sh` 报错

**解决**:
1. 检查是否安装了 SGLang: `python3 -c "import sglang; print(sglang.__version__)"`
2. 如果未安装: `pip install "sglang[all]"`
3. 检查端口是否被占用: `lsof -i :4001`

---

## 📁 文件清单

所有脚本位于: `~/.qclaw/workspace/scripts/`

| 文件 | 用途 |
|------|------|
| `auto_deploy_dual_engine.sh` | 一键部署到服务器 |
| `setup_ccswitch_dual_engine.py` | CC Switch 插件 |
| `monitor_dual_engine.py` | 实时监控 |
| `benchmark_vllm_vs_sglang.py` | 性能对比 |
| `dual_engine_manager.sh` | 总控菜单 |
| `switch_codex_engine.sh` | 快速切换（修改配置文件） |
| `start_vllm_with_cache.sh` | vLLM 启动脚本（本地） |
| `start_vllm_quick.sh` | vLLM 快速启动（本地） |
| `install_sglang.sh` | SGLang 安装脚本（服务器） |
| `test_vllm_cache.py` | 测试 vLLM 缓存 |

---

## 🎯 下一步

1. **运行一键部署**: `bash auto_deploy_dual_engine.sh`
2. **设置 CC Switch**: `python3 setup_ccswitch_dual_engine.py`
3. **启动监控**: `python3 monitor_dual_engine.py`
4. **在 Codex 中测试**
5. **根据场景选择引擎**

---

## 💡 高级优化

### vLLM 进阶优化

编辑 `~/start_vllm.sh`（在服务器上）:
```bash
--gpu-memory-utilization 0.98  # 更高显存利用率
--tensor-parallel-size 2        # 多卡并行
--max-num-seqs 128              # 降低并发，提升单请求速度
```

### SGLang 进阶优化

编辑 `~/start_sglang.sh`（在服务器上）:
```bash
--tp 2                          # 多卡并行
--mem-fraction-static 0.98      # 更高显存利用率
--context-length 65536          # 更大上下文
```

---

## 📞 支持

如果遇到问题:
1. 查看日志: `tail -f ~/vllm.log` 或 `~/sglang.log`
2. 运行监控: `python3 monitor_dual_engine.py`
3. 重新部署: `bash auto_deploy_dual_engine.sh`
4. 寻求帮助: 联系开发者

---

**祝你使用愉快！** 🚀
