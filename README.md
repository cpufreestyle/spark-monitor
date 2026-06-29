# NVIDIA DGX Spark 监控服务

## 功能

- ✅ 实时监控 GPU/CPU/内存/温度
- ✅ 模型管理（启动/停止/查看状态）
- ✅ Web 仪表盘（http://localhost:8888）
- ✅ 自动刷新（3 秒间隔）

## 使用方法

```bash
# 启动监控服务
python3 monitor.py

# 访问仪表盘
open <INTERNAL_URL_REMOVED>
```

## 配置

- 修改 `monitor.py` 中的 `SSH_HOST`, `SSH_PORT`, `SSH_USER`, `SSH_PASS`
- 修改 `MODELS_CONFIG` 添加模型配置

## 依赖

- Python 3.7+
- paramiko
- http.server (内置)

## 部署

已部署到 NVIDIA DGX Spark (73.237.141.115:1919)
