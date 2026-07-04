# Spark 服务器模型部署规范

## 核心原则

**永远不要使用默认上下文长度！** 必须显式设置 `--max-model-len`，避免 OOM。

## 内存预算

DGX Spark GPU 总内存：**121 GB**

预留安全边界：**10-15%**（~12-18 GB）

各模型内存预算：
- **Qwen3.5-122B (MoE)**：~100 GB（激活 10B 参数，NVFP4 量化） → `--max-model-len 32768`
- **Qwen3.6-27B (稠密)**：~60 GB（27B 参数，NVFP4 量化） → `--max-model-len 32768`
- **更小模型**（如 14B、9B）：~30-40 GB → `--max-model-len 16384`

## 部署模板

```bash
docker run -d \
  --name <模型ID> \
  --gpus all \
  -p <主机端口>:<容器端口> \
  -v /home/nvdspk01/models:/models \
  vllm/vllm-openai:latest \
    --model <模型路径> \
    --host 0.0.0.0 \
    --port <容器端口> \
    --trust-remote-code \
    --max-model-len <上下文长度> \
    --gpu-memory-utilization 0.85
```

### 参数说明

| 参数 | 作用 | 推荐值 |
|------|------|--------|
| `--max-model-len` | 限制上下文长度（Token 数） | 32768（通用）、16384（更小模型） |
| `--gpu-memory-utilization` | GPU 内存利用率上限 | 0.85（默认值，可省略） |
| `--dtype` | 强制数据类型 | `half`（FP16）、`auto`（默认） |

## 预定义配置

### 1. Qwen3.5-122B (MoE)

```bash
docker run -d \
  --name qwen35-122b \
  --gpus all \
  -p 8000:8000 \
  -v /home/nvdspk01/models:/models \
  vllm/vllm-openai:latest \
    --model /models/nv-community/Qwen3.5-122B-A10B-NVFP4 \
    --host 0.0.0.0 \
    --port 8000 \
    --trust-remote-code \
    --max-model-len 32768
```

- **GPU 内存占用**：~100 GB
- **适用场景**：复杂推理、代码生成

### 2. Qwen3.6-27B (稠密)

```bash
docker run -d \
  --name qwen36-27b \
  --gpus all \
  -p 8001:8000 \
  -v /home/nvdspk01/models:/models \
  vllm/vllm-openai:latest \
    --model /models/nvidia__Qwen3.6-27B-NVFP4 \
    --host 0.0.0.0 \
    --port 8000 \
    --trust-remote-code \
    --max-model-len 32768 \
    --gpu-memory-utilization 0.85
```

- **GPU 内存占用**：~55 GB
- **适用场景**：日常对话、快速响应

## 检查清单

部署任何新模型前，必须确认：

- [ ] `launch_cmd` 中包含 `--max-model-len` 参数
- [ ] 端口映射正确（主机端口 ≠ 容器端口，避免冲突）
- [ ] Docker 容器名唯一（不与已有容器重名）
- [ ] `status_cmd` 中的容器名和端口与 `launch_cmd` 一致
- [ ] 模型路径在服务器上存在（`/models/...`）

## 故障处理

### OOM 告警

如果看到 GPU 内存占用 > 110 GB：
1. 立即 `docker stop <容器名>`
2. 检查 `nvidia-smi` 确认释放
3. 降低 `--max-model-len`（例如从 32768 降到 16384）
4. 重新启动

### 上下文长度不足

如果用户反馈"输出截断"或"上下文不够"：
1. 先检查当前 `--max-model-len` 值
2. 如果 < 32768，可以尝试增加到 49152（需确保不 OOM）
3. 如果已经是 32768 且 OOM，考虑换更小模型

## 更新记录

- **2026-07-03**：创建规范，强制所有模型加 `--max-model-len`
- **2026-07-03**：修正 Qwen3.6-27B 配置（端口 8001，加内存限制）
