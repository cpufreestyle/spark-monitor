# 用 Docker 部署 SGLang

## 🚀 快速开始

### 1. 在服务器上拉取镜像

```bash
ssh -p 1919 nvdspk01@73.237.141.115

# 拉取官方镜像
docker pull sglang/server:latest
```

### 2. 启动容器

```bash
docker run -d \
    --name sglang-server \
    --gpus all \
    -v /path/to/models:/models \
    -p 4001:4001 \
    sglang/server:latest \
    python3 -m sglang.launch_server \
        --model-path /models/Qwen3.6-27B \
        --port 4001 \
        --tp 1 \
        --dtype float16
```

### 3. 查看日志

```bash
docker logs -f sglang-server
```

### 4. 停止容器

```bash
docker stop sglang-server
```

---

## 🔧 修改引擎配置

在 `config/models.json` 中，将 SGLang 的启动命令改为 Docker：

```json
{
  "id": "sglang",
  "name": "SGLang (Docker)",
  "port": 4001,
  "launch_cmd": "docker start sglang-server",
  "stop_cmd": "docker stop sglang-server",
  "status": "stopped"
}
```

---

## ✅ 优点

- ✅ 不用编译（省时省力）
- ✅ 环境隔离（不污染系统）
- ✅ 官方维护（兼容性更好）

## ⚠️ 缺点

- ⚠️ 需要 Docker 和 NVIDIA Container Toolkit
- ⚠️ 模型文件需要挂载到容器
