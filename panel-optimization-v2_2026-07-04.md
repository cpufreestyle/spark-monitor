# Spark 面板优化 v2.0

## 时间
2026-07-04 01:11 GMT+8

## 优化内容

### 1. GPU 数据修复
- **问题**: `nvidia-smi` 返回 `0, NVIDIA GB10, 43, 0 %, 0 %, [N/A], [N/A], 11.14 W`，8 字段含 [N/A]
- **修复**: 解析逻辑正确处理 8 字段格式，[N/A] 显示为"共享"（GB10 统一内存架构）
- **之前**: GPU name 显示 "N/A"，温度/功耗全为 0
- **之后**: "NVIDIA GB10", 45°C, 11.21W

### 2. UI 美化
- 暗色玻璃拟态（glass morphism）设计
- CSS 变量统一配色系统
- 脉冲动画状态指示灯
- 卡片 hover 效果
- 响应式布局（移动端适配）
- 背景径向渐变

### 3. LiteLLM 状态面板（新增）
- 实时显示 LiteLLM 进程状态（PID、运行/停止）
- Healthy/Unhealthy 计数
- 9 个模型映射列表（chips 展示）
- 独立采集线程（15 秒周期）
- 一键重启 LiteLLM
- 查看日志

### 4. 服务管理（新增）
- 重启 vLLM Docker 容器（`docker restart qwen36-27b`）
- 重启 LiteLLM（`pkill + nohup litellm`）
- 查看 vLLM / LiteLLM / Docker 日志
- 推理测试（直接发送 prompt 到 vLLM，返回延迟和 token 统计）

### 5. 模型状态检测修复
- **问题**: `/health` 端点返回空 body（vLLM 200 无内容），检测误判为 stopped
- **修复**: 改用 `docker ps --filter name=` 检查容器运行状态 + `/v1/models` API 验证

## 技术变更
- `monitor.py`: 42K → 56K
- 新增 3 个 SSH 执行函数: `restart_litellm()`, `restart_vllm()`, `test_inference()`
- 新增 `litellm_status_loop()` 线程（15 秒采集周期）
- 新增 API endpoints: `/api/litellm`, `/api/service/{name}/restart`, `/api/service/{name}/log`, `/api/test`
- `COLLECT_CMD`: 增加 `memory.used` 和 `memory.total` 字段到 GPU 查询

## 链路架构
```
面板 (localhost:8888)
  → SSH → 服务器 (73.237.141.115:1919)
    → nvidia-smi / docker ps / curl health / ps aux
    → LiteLLM (:4000) → vLLM (:8001) → Qwen3.6-27B
```

## 文件
- `/Users/a1-6/.qclaw/workspace/spark-monitor/monitor.py` (主文件)
- `/Users/a1-6/.qclaw/workspace/spark-monitor/config/models.json` (模型配置，未修改)
