# Spark Monitor

> **GPU 推理服务器的监控与模型管理平台** —— 一块面板管住四种推理后端、多台主机，
> 3 秒一次采集、60 分钟历史、LiteLLM 用量成本，外加一套 Liquid Glass 界面。

![测试](https://img.shields.io/badge/tests-149%20passed-brightgreen)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![依赖](https://img.shields.io/badge/前端依赖-0-success)
![后端](https://img.shields.io/badge/backends-vLLM%20%7C%20SGLang%20%7C%20llama.cpp%20%7C%20ds4-orange)

![仪表盘](docs/screenshots/scene5.png)

---

## 为什么是它

跑大模型的机器，通常同时装了好几个推理框架：vLLM 吞吐高、SGLang 缓存强、llama.cpp 轻量、
ds4 省显存。它们的启停方式、端口、状态检测命令各不相同，于是「现在到底跑的是哪个、占了多少
显存、谁在吃 token」就成了日常问题。

Spark Monitor 把这些问题收进一块面板：SSH 到远端执行 Docker / 进程命令，统一成一套模型
生命周期 API，再把 GPU、内存、磁盘、历史趋势和用量成本画出来。

## 功能

| 能力 | 说明 |
|---|---|
| **四种推理后端** | vLLM / SGLang / llama.cpp（llama-server）/ ds4，`config/models.json` 声明式注册，启动、停止、状态检测命令全部可配 |
| **多主机** | `config/hosts.json` 注册主机，按 GPU 厂商走 `nvidia-smi` / `rocm-smi`；模型条目用 `host` 字段归属主机，所有操作按主机路由 |
| **3 秒采集** | 后台线程定时采集 GPU 利用率 / 显存 / 温度 / 功耗、系统内存、磁盘、负载 |
| **历史趋势** | 每主机环形缓冲（默认 60 分钟，`SPARK_HISTORY_MINUTES` 可调），`GET /api/history` 桶均降采样 ≤240 点/主机，前端纯 SVG 折线，零依赖 |
| **用量与成本** | 采集循环顺带拉 LiteLLM `/global/activity` 与 `/spend/logs`，`GET /api/usage` 按模型聚合请求数 / Token / 花费 |
| **内存保护** | 启动前检查显存余量，超阈值拒绝启动；OOM 保护会停掉低优先级模型 |
| **稳健的 SSH** | 统一走 `ssh_utils`：重试 + 指数退避 + 熔断冷却 + 中文错误分类，远端抖动不会拖垮面板 |
| **界面** | Liquid Glass 玻璃材质（`backdrop-filter` 分层 + 镜面高光），默认黑金皮肤，右上角一键切回标准绿 |
| **可验证** | `pytest` 149 项，覆盖 API 路由契约、配置不变量、SSH 错误分类、冷却曲线、用量聚合 |

![四种后端](docs/screenshots/scene3.png)

## 架构

```
浏览器  ──HTTP──►  monitor.py  :8888        面板 / REST API
                      │
                      ├── 采集线程（3s）：GPU、内存、磁盘 → 环形缓冲
                      ├── 历史：/api/history（降采样）· /api/usage（LiteLLM）
                      │
                      └── ssh_utils（paramiko）
                              │  重试 / 退避 / 熔断
                              ▼
                        远端主机（可多台）
                          ├─ Docker: vLLM :8001 · SGLang :8012 · llama.cpp :8111 · ds4 :8200
                          └─ LiteLLM :4000 → 模型别名

engine_switcher.py :8889   独立的引擎切换面板（遍历 config/models.json）
```

## 快速开始

```bash
git clone https://gitee.com/cpufreestyle/spark-monitor-public.git
cd spark-monitor

python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt      # 国内可加 -i https://pypi.tuna.tsinghua.edu.cn/simple

cp .env.example .env                             # 填 SSH 主机 / 端口 / 用户 / 密码
./.venv/bin/python3 monitor.py                   # → http://127.0.0.1:8888
```

引擎切换面板：

```bash
./.venv/bin/python3 engine_switcher.py           # → http://127.0.0.1:8889
```

## 配置

### `.env`

| 变量 | 默认 | 说明 |
|---|---|---|
| `SPARK_SSH_HOST` / `_PORT` / `_USER` / `_PASS` | — | 主主机凭据（**只能放这里，禁止硬编码**） |
| `SPARK_HTTP_PORT` | `8888` | 面板端口 |
| `SPARK_ENGINE_HTTP_PORT` | `8889` | 引擎切换面板端口 |
| `SPARK_MODELS_DIR` | — | 远端模型目录 |
| `SPARK_HISTORY_MINUTES` | `60` | 历史环形缓冲时长 |
| `SPARK_LITELLM_TRACK_USAGE` | 未设 | 设为 `1` 时，`sync_litellm_config` 会向生成的配置写入 sqlite `database_url`，开启用量跟踪 |
| `SPARK_ALERT_WEBHOOK` | 未设 | 告警 webhook（企业微信 / 钉钉 / Slack），强制 https |

> 多主机：`config/hosts.json` 里每台主机用 `credential_env` 指定凭据前缀，
> 例如 `SPARK_AMD395` → `SPARK_AMD395_HOST` / `_PORT` / `_USER` / `_PASS`。

### `config/models.json`

每个模型声明 `id` / `name` / `model_path` / `default_backend` / `incompatible_backends`，
以及各后端的 `image`、`container_name`、`launch_cmd`、`stop_cmd`、`status_cmd`。

> ⚠️ Docker 命令模板注意花括号：f-string / `.format()` 模板内写 `{{{{.Names}}}}`，
> 普通字符串内写 `{{.Names}}`。写错不会报错，只会让 `docker ps` 静默返回空。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/status` | 全量状态（按主机聚合的采集快照） |
| GET | `/api/models` | 模型列表与实时状态 |
| GET | `/api/history` | 历史趋势（≤240 点/主机） |
| GET | `/api/usage` | LiteLLM 用量与成本聚合 |
| GET | `/api/litellm` | LiteLLM 健康与模型别名 |
| GET | `/api/service/<id>/log` | 服务日志 |
| POST | `/api/models/<id>/start` · `/stop` · `/switch` | 模型生命周期 |
| POST | `/api/service/<id>/restart` | 重启服务 |

## 目录结构

```
monitor.py              主服务：采集、模型 API、面板
engine_switcher.py      独立引擎切换面板
ssh_utils.py            .env 加载、SSH 连接池、重试/熔断、多主机
model_config.py         模型配置读写（mtime 缓存 + 原子写 + .bak 回退）
config/hosts.json       主机注册表
config/models.json      模型与后端命令
templates/dashboard.html 面板（Liquid Glass / 黑金主题）
scripts/                部署、基准测试、图标生成、桌面快捷方式
docs/video/             致敬版宣传片与全套制作脚本
test_monitor.py         149 项测试
```

## 测试

```bash
./.venv/bin/python3 -m pytest test_monitor.py -q
# 149 passed
```

## 介绍视频

[![视频](docs/screenshots/scene1.png)](https://www.bilibili.com/video/BV17qsH69Euq/)

74 秒，本地克隆配音 + 8 个分镜 + 烧录字幕，全流程脚本在 [`docs/video/`](docs/video/)。画面中的数值为演示示意。

## 已知限制

- 面板是**单机自用**定位：没有多用户、没有鉴权，别直接暴露到公网（建议只监听 `127.0.0.1`，或放在反向代理后面加一层认证）
- 远端不可达时会进入熔断冷却，面板显示「远端未授权 / 不可达」，不会静默空转
- 用量统计依赖 LiteLLM 配了 `database_url`；没开库时 `/api/usage` 返回 `enabled: false` 并给出开启指引
- 前端为零依赖手写 SVG / CSS，没有构建步骤，改动直接在 `templates/dashboard.html`

## 许可

暂未指定开源许可证。在正式确定之前，请勿直接用于商业分发；需要授权或想讨论许可证，欢迎开 issue。
