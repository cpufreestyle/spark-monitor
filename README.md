# Spark Monitor

> **GPU 推理服务器的监控与模型管理平台** —— 一块面板管住四种推理后端、多台主机，
> 3 秒一次采集、60 分钟历史、LiteLLM 用量成本，外加一套 Liquid Glass 界面。
>
> **Monitor and manage your GPU inference boxes** — four backends, multiple hosts,
> 3-second sampling, 60 minutes of history, LiteLLM usage & cost, behind a Liquid Glass UI.

![tests](https://img.shields.io/badge/tests-149%20passed-brightgreen)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![deps](https://img.shields.io/badge/frontend%20deps-0-success)
![backends](https://img.shields.io/badge/backends-vLLM%20%7C%20SGLang%20%7C%20llama.cpp%20%7C%20ds4-orange)
![license](https://img.shields.io/badge/license-MIT-blue)

![dashboard](docs/screenshots/scene5.png)

---

## 为什么 / Why

跑大模型的机器上通常同时装了好几个推理框架：vLLM 吞吐高、SGLang 缓存强、llama.cpp 轻量、
ds4 省显存。它们的启停方式、端口、状态检测命令各不相同，于是「现在到底跑的是哪个、占了多少
显存、谁在吃 token」就成了日常问题。Spark Monitor 把这些问题收进一块面板：SSH 到远端执行
Docker / 进程命令，统一成一套模型生命周期 API，再把 GPU、内存、磁盘、历史趋势和用量成本画出来。

Machines that serve LLMs usually carry several runtimes at once — vLLM for throughput,
SGLang for prefix caching, llama.cpp for small boxes, ds4 for tight VRAM. Each has its own
start/stop command, port and health probe, so "what is actually running, how much VRAM is
left, who is burning tokens" becomes a daily chore. Spark Monitor folds all of it into one
panel: it SSHes into the host, runs Docker / process commands, exposes a single model
lifecycle API, and charts GPU, memory, disk, history and cost.

## 功能 / Features

| 功能 · Feature | 说明 · Notes |
|---|---|
| **四种推理后端**<br>Four backends | vLLM / SGLang / llama.cpp（llama-server）/ ds4，`config/models.json` 声明式注册，启动 / 停止 / 状态检测命令全部可配<br>Declarative registry in `config/models.json`; every start / stop / status command is configurable |
| **多主机**<br>Multi-host | `config/hosts.json` 注册主机，按 GPU 厂商走 `nvidia-smi` / `rocm-smi`；模型条目用 `host` 字段归属主机，操作按主机路由<br>Hosts live in `config/hosts.json`; `nvidia-smi` or `rocm-smi` per host; models route by their `host` field |
| **3 秒采集**<br>3s sampling | 后台线程采集 GPU 利用率 / 显存 / 温度 / 功耗、系统内存、磁盘、负载<br>A background thread samples GPU utilisation, VRAM, temperature, power, RAM, disk and load |
| **历史趋势**<br>History | 每主机环形缓冲（默认 60 分钟，`SPARK_HISTORY_MINUTES` 可调）；`/api/history` 桶均降采样 ≤240 点/主机，前端纯 SVG 折线、零依赖<br>Per-host ring buffer (60 min by default); `/api/history` downsamples to ≤240 points per host; rendered as dependency-free SVG |
| **用量与成本**<br>Usage & cost | 采集循环顺带拉 LiteLLM `/global/activity` 与 `/spend/logs`，`/api/usage` 按模型聚合请求数 / Token / 花费<br>The same SSH pass queries LiteLLM `/global/activity` and `/spend/logs`; `/api/usage` aggregates requests, tokens and spend per model |
| **内存保护**<br>VRAM guard | 启动前检查显存余量，超阈值拒绝启动；OOM 保护会停掉低优先级模型<br>Refuses to start when free VRAM is below threshold; OOM protection stops low-priority models first |
| **稳健的 SSH**<br>Resilient SSH | 统一走 `ssh_utils`：重试 + 指数退避 + 熔断冷却 + 中文错误分类<br>All remote calls go through `ssh_utils`: retry, exponential backoff, circuit-breaker cooldown, classified errors |
| **界面**<br>UI | Liquid Glass 玻璃材质（`backdrop-filter` 分层 + 镜面高光），默认黑金皮肤，一键切回标准绿<br>Layered `backdrop-filter` glass with specular highlights; black-gold theme by default, one click back to green |
| **可验证**<br>Verified | `pytest` 149 项，覆盖 API 路由契约、配置不变量、SSH 错误分类、冷却曲线、用量聚合<br>149 pytest cases covering route contracts, config invariants, error classification, cooldown curves and usage aggregation |

![four backends](docs/screenshots/scene3.png)

## 架构 / Architecture

```
browser --HTTP--> monitor.py :8888            panel + REST API
                    |
                    |- collect thread (3s): GPU / RAM / disk -> ring buffer
                    |- history: /api/history (downsampled) . /api/usage (LiteLLM)
                    |
                    +- ssh_utils (paramiko): retry / backoff / circuit breaker
                            |
                            v
                        remote hosts (1..N)
                          |- Docker: vLLM :8001 . SGLang :8012 . llama.cpp :8111 . ds4 :8200
                          +- LiteLLM :4000 -> model aliases

engine_switcher.py :8889   standalone engine-switch panel
```

## 快速开始 / Quick start

```bash
git clone https://gitee.com/cpufreestyle/spark-monitor-public.git
cd spark-monitor

python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt      # CN mirror: -i https://pypi.tuna.tsinghua.edu.cn/simple

cp .env.example .env                             # fill SSH host / port / user / password
./.venv/bin/python3 monitor.py                   # -> http://127.0.0.1:8888
```

```bash
./.venv/bin/python3 engine_switcher.py           # -> http://127.0.0.1:8889
make test                                        # 149 tests, same as pytest
```

## 配置 / Configuration

### `.env`

| 变量 · Variable | 默认 · Default | 说明 · Notes |
|---|---|---|
| `SPARK_SSH_HOST` / `_PORT` / `_USER` / `_PASS` | — | 主主机凭据，**只能放这里，禁止硬编码**<br>Primary host credentials; never hard-code them |
| `SPARK_HTTP_PORT` | `8888` | 面板端口 · Panel port |
| `SPARK_ENGINE_HTTP_PORT` | `8889` | 引擎切换面板 · Engine-switch panel |
| `SPARK_MODELS_DIR` | — | 远端模型目录 · Remote model directory |
| `SPARK_HISTORY_MINUTES` | `60` | 历史缓冲时长 · History window |
| `SPARK_LITELLM_TRACK_USAGE` | 未设 · unset | 设为 `1` 时向生成的 LiteLLM 配置写入 sqlite `database_url`，开启用量跟踪<br>Set to `1` to inject a sqlite `database_url` into the generated LiteLLM config |
| `SPARK_ALERT_WEBHOOK` | 未设 · unset | 告警 webhook（企业微信 / 钉钉 / Slack），强制 https<br>Alert webhook (WeCom / DingTalk / Slack), https only |

多主机：`config/hosts.json` 里每台主机用 `credential_env` 指定凭据前缀，例如 `SPARK_AMD395`
→ `SPARK_AMD395_HOST` / `_PORT` / `_USER` / `_PASS`。

Multi-host: each entry in `config/hosts.json` names a `credential_env` prefix, e.g.
`SPARK_AMD395` -> `SPARK_AMD395_HOST` / `_PORT` / `_USER` / `_PASS`.

### `config/models.json`

每个模型声明 `id` / `name` / `model_path` / `default_backend` / `incompatible_backends`，
以及各后端的 `image`、`container_name`、`launch_cmd`、`stop_cmd`、`status_cmd`。

Each model declares `id` / `name` / `model_path` / `default_backend` / `incompatible_backends`,
plus per-backend `image`, `container_name`, `launch_cmd`, `stop_cmd` and `status_cmd`.

> ⚠️ Docker 命令模板注意花括号：f-string / `.format()` 模板内写 `{{{{.Names}}}}`，
> 普通字符串内写 `{{.Names}}`。写错不会报错，只会让 `docker ps` 静默返回空。
>
> Brace doubling matters: `{{{{.Names}}}}` inside an f-string / `.format()` template,
> `{{.Names}}` inside a plain string. Getting it wrong fails silently — `docker ps` just
> returns an empty set.

## API

| 方法 · Method | 路径 · Path | 说明 · Notes |
|---|---|---|
| GET | `/api/status` | 全量状态快照（按主机聚合）· Full status snapshot per host |
| GET | `/api/models` | 模型列表与实时状态 · Models with live state |
| GET | `/api/history` | 历史趋势（≤240 点/主机）· Downsampled history |
| GET | `/api/usage` | LiteLLM 用量与成本 · Usage and cost |
| GET | `/api/litellm` | LiteLLM 健康与模型别名 · Health and aliases |
| GET | `/api/service/<id>/log` | 服务日志 · Service log |
| POST | `/api/models/<id>/start` · `/stop` · `/switch` | 模型生命周期 · Model lifecycle |
| POST | `/api/service/<id>/restart` | 重启服务 · Restart service |

## 目录结构 / Layout

```
monitor.py               主服务：采集、模型 API、面板 · main service
engine_switcher.py       独立引擎切换面板 · engine-switch panel
ssh_utils.py             .env 加载、SSH 连接池、重试/熔断、多主机 · SSH plumbing
model_config.py          模型配置读写（mtime 缓存 + 原子写 + .bak 回退）
config/hosts.json        主机注册表 · host registry
config/models.json       模型与后端命令 · models and backend commands
templates/dashboard.html 面板（Liquid Glass / 黑金主题）· dashboard
scripts/                 部署、基准测试、图标生成、桌面快捷方式、公开版导出
docs/video/              致敬版宣传片与全套制作脚本 · promo video sources
test_monitor.py          149 项测试 · tests
```

## 测试 / Tests

```bash
./.venv/bin/python3 -m pytest test_monitor.py -q   # or: make test
# 149 passed
```

## 介绍视频 / Video

[![video](docs/screenshots/scene1.png)](https://www.bilibili.com/video/BV17qsH69Euq/)

74 秒，本地克隆配音 + 8 个分镜 + 烧录字幕，全流程脚本在 [`docs/video/`](docs/video/)。
画面中的数值为演示示意。

74 seconds: locally cloned voice, 8 storyboard frames, burned-in subtitles. All scripts live in
[`docs/video/`](docs/video/). Numbers in the frames are illustrative, not a live capture.

## 已知限制 / Known limits

- **没有鉴权，别直接暴露公网**：建议只监听 `127.0.0.1`，或放在反向代理后面加一层认证<br>
  **No authentication** — bind to `127.0.0.1` or put it behind an authenticating reverse proxy
- 远端不可达时进入熔断冷却，面板显示「远端未授权 / 不可达」，不会静默空转<br>
  Unreachable hosts trip a cooldown and surface a classified error instead of spinning silently
- 用量统计依赖 LiteLLM 配了 `database_url`，否则 `/api/usage` 返回 `enabled: false` 并给出开启指引<br>
  Usage needs LiteLLM's `database_url`; otherwise `/api/usage` returns `enabled: false` with instructions
- 前端零依赖手写 SVG / CSS，没有构建步骤，改动直接落在 `templates/dashboard.html`<br>
  The frontend is hand-written SVG/CSS with no build step — edit `templates/dashboard.html` directly

## 许可 / License

MIT，见 [LICENSE](LICENSE)。

MIT — see [LICENSE](LICENSE).
