# Spark LiteLLM 启动记录 (2026-07-03)

## 结果

**LiteLLM + vLLM 已成功启动并外部可达！**

### 当前运行服务

| 服务 | 端口 | 状态 |
|------|------|------|
| vLLM (Docker) | 8001 | ✅ 模型已加载，/v1/models 正常 |
| LiteLLM | 4000 | ✅ healthy_count=1，/v1/responses 正常 |
| Spark 面板 | 8888 | 本地面板监控 |

### 外部访问端点
- **API Base**: `http://73.237.141.115:4000/v1`
- **Model**: `qwen36-nvfp4`
- **API Key**: 任意值（LiteLLM 用 drop_params）

### vLLM Docker 启动命令
```bash
docker run -d \
  --name qwen36-27b \
  --gpus all \
  -p 8001:8000 \
  -v /home/nvdspk01/models:/models \
  vllm/vllm-openai:latest \
  --model /models/nvidia__Qwen3.6-27B-NVFP4 \
  --host 0.0.0.0 --port 8000 \
  --trust-remote-code \
  --max-model-len 32768 \
  --gpu-memory-utilization 0.85
```

### LiteLLM 配置
文件：`/tmp/litellm_config.yaml`
```yaml
model_list:
  - model_name: qwen36-nvfp4
    litellm_params:
      model: openai//models/nvidia__Qwen3.6-27B-NVFP4
      api_base: http://127.0.0.1:8001/v1
      api_key: sk-local
litellm_settings:
  drop_params: true
```

启动命令：`litellm --config /tmp/litellm_config.yaml --port 4000 --host 0.0.0.0`

### 重要发现

1. **服务器是 NAT 内网**：内网 IP `192.168.0.52`，公网 `73.237.141.115`（路由器转发）
2. **端口 8001 不通外部**：TCP 可连但 HTTP 超时（路由器未转发 8001）
3. **端口 4000 外部可达**：LiteLLM 端口 4000 成功从外部访问 ✅
4. **vLLM 必须在 Docker 内运行**：conda 环境被重置后 vLLM 模块消失，需通过 Docker 部署

### 已知问题

- 内存占用 91%（~110GB/121GB），Qwen3.6-27B 模型占用
- 有 2 个僵尸进程
- 面板 `models.json` 的 vLLM launch_cmd 仍用 `--network host`，实际用 bridge network（不影响功能）

### 路由端口转发现状

| 端口 | 外部 | 内部 | 状态 |
|------|------|------|------|
| 22 | ❌ 不可达 | SSH | (需 1919) |
| 1919 | ✅ | 22 | SSH 专用 |
| 4000 | ✅ | LiteLLM | **Codex 用这个** |
| 8001 | ❌ 超时 | vLLM Docker | 路由器未转发 |
