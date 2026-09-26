# Spark Monitor 重构进度交接（2026-09-24）

面向接手继续做代码优化的人。运维值班内容不在此文，排障走 `/spark-ops-diagnose`。

## 0. 当前状态：一句话

三阶段重构计划的 **Phase 1（代码质量）与 Phase 2（运行性能）已完成并已提交**，Phase 3（架构拆分）零进度。

### 核验依据（接手请先自己跑一遍，勿轻信本文）

| 项 | 值 |
|---|---|
| HEAD | `fae94e2` |
| 工作树 | 干净（仅本文档未跟踪），`monitor.py` 磁盘 blob == HEAD blob == `0b955ff47dd6d2d943f2de9141c50c2761f32db5` |
| 测试 | `47 tests collected`，全部通过（命令见 §3） |
| 文件规模 | monitor.py 2564 / ssh_utils.py 341 / engine_switcher.py 467 / test_monitor.py 430 |

> **给接手人的提醒**：本项目存在一条历史会话摘要，把 Phase 1/2 描述成"本会话正在做、尚未提交"。这是错的——这些改动早在 `d621f07 (feat: 多主机监控支持 v2.3)` 就进了 HEAD（用 `git log -S _safe_json_loads -- monitor.py` 可验证）。**不要重做 Phase 1/2**，直接从 Phase 3 开始。

## 1. 已落地清单（全部在 HEAD 中）

### Phase 1 代码质量：消除重复 + 拆解巨型函数

| 产物 | 位置 | 作用 |
|---|---|---|
| `exec_on()` | `ssh_utils.py:337` | 按 `host_id` 统一路由到主/非主主机连接。原先 monitor.py 与 engine_switcher.py 各有一份本地实现，engine_switcher 那份还绕过了 `ssh_exec` 的状态跟踪（静默 bug，已修）。去重证明：`grep -n "^def exec_on" monitor.py engine_switcher.py` 无输出 |
| `_json_response()` | `monitor.py:2434` | 取代 do_GET/do_POST 中 9 处手写 JSON 响应 |
| `_handle_ssh_error()` | `monitor.py:128` | 主主机走 `_reset_ssh`，其余走 `reset_host_client` |
| `_stop_all_backends()` | `monitor.py:136` | `stop_model` 复用 |
| `_restart_litellm_process()` | `monitor.py:891` | `restart_litellm` / `sync_litellm_config` 共用 |
| `parse_raw()` 拆分 | `monitor.py:672`（入口），子解析器 549/629/642 | 原单一巨函数 → section 级子解析器 |
| `_refresh_host_models()` 拆分 | `monitor.py:1070`，协作函数 947/960/994/1036 | 自动删除缺失模型 / 自动登记新模型 / 三态判定 / 未配置模型构建 |
| `_launch_model()` 拆分 | `monitor.py:1427`，协作函数 1356/1385 | 资源独占停机等 + 显存/内存安全门槛 |

### Phase 2 运行性能

| 产物 | 位置 | 收益 |
|---|---|---|
| `_safe_json_loads()` | `monitor.py:103` | 收散 6 处 `try/except json.loads`（litellm HEALTH/MODELS、AMD GPU_JSON/GPU_PROC、docker API RESP、`_read_body`） |
| models.json mtime 缓存 | `load_models_config()` `monitor.py:178`；缓存字典 175 | 采集线程每 3s 调一次，配置未变时**跳过文件读取与 JSON 解析**。`save_models_config()` 在 226 行处把 mtime 归零做失效 |
| API 响应预裁剪 | `_build_slim_models()` `monitor.py:113`，写入点 1174 与 2545 | `/api/models` 被前端每 5s 轮询，原先每次请求重建全部 dict；现由 `model_status_loop` 预先算好放入 `models_state["slim_models"]` |
| 多主机并行采集 | `_collect_host()` `monitor.py:739`，`collect_loop()` `monitor.py:761` | 多主机用 `ThreadPoolExecutor` 并发；单主机走直接调用不建线程池。N 台主机最坏耗时从 `N×10s` 降到 `~10s` |

**有意保留未改的两处**（判断过，风险大于收益）：

1. `docker ps --format` 常量大统一。不同调用点的转义层数不一致（有的 2 层花括号、有的 4 层），合并容易把能跑的命令改坏。相关踩坑见项目记忆 `python-docker-ps.md`。
2. `monitor.py:1332` 那次裸 `json.loads`。它**需要**在解析失败时抛异常，由外层 except 转成 `{"success": False, "error": ...}` 返回给调用方；换成静默兜底反而会吞掉真错误。（全文仅剩这一处及 `_safe_json_loads` 内部 103–108 行的 `json.loads`，可用 `grep -n "json.loads" monitor.py` 复核。）

## 2. 待办：Phase 3（未开始，零进度）

按建议施工顺序排列。

### 2.1 HTML 外置 —— 收益最大，先做

- **现状**：`DASHBOARD_HTML` 原始字符串字面量占 `monitor.py:1482–2405`，**924 行，是全文件 36%**。这就是 monitor.py 涨到 2564 行的主因。
- **目标**：抽到 `templates/dashboard.html`，启动时读入一次。
- **注意**：`git grep '^DASHBOARD_HTML'` 只有 1482 一处赋值，但它被 `self.wfile.write(DASHBOARD_HTML.encode(...))` 消费。文件 IO 要放在模块级、进程启动时读一次，不要放进请求处理函数（否则每请求读盘）。
- **风险**：低，但要确认没有 f-string 插值依赖——它是 `r"""` 原始字符串，理论上不含 `{}` 格式化，动手前请自己 grep 复核。

### 2.2 抽出 `model_config.py`

- **动机（实测到的分歧，不只是"以后可能重复"）**：`engine_switcher.py:35` 有自己独立的 `load_engines_config()`，直接读 `config/models.json`，**既没有 Phase 2 刚加的 mtime 缓存，也没有 `.bak` 回退**。也就是说 models.json 损坏时 monitor.py 能从备份恢复、engine_switcher.py 不能；两边解析逻辑还会继续漂移。
- **目标**：把读取/校验/字段定义收敛到单一模块，monitor.py 与 engine_switcher.py 共同依赖。
- **风险**：中。engine_switcher 需要的是"按后端展开的扁平引擎列表"，monitor 需要的是"模型→backends 嵌套"，两者形状不同——共享底层读取，保留各自视图转换层。

### 2.3 测试补全

- **现状**：`test_monitor.py` 从 monitor 导入的符号仅限 `_parse_sections, _to_num, parse_raw, check_model_alert, check_memory_protection, generate_model_config` 及状态量，另有第 293 行的 `build_collect_cmd, model_host, PRIMARY_HOST, _collect_host`。9 个测试类：`TestParseSections / TestToNum / TestParseRaw / TestCheckModelAlert / TestCheckMemoryProtection / TestGenerateModelConfig / TestMultiHost / TestCollectHost / TestCircuitBreaker`。
- **明确缺口**（本次重构新增、当前无直接单测）：
  - `_safe_json_loads` —— 应测非法 JSON 返回 default、空串、None 输入
  - `load_models_config` mtime 缓存 —— **最高优先级**：缓存最容易出"改了配置不生效"这类难查问题。须覆盖"mtime 变化后确实重新读取"和 `save_models_config()` 后缓存确实失效
  - `_build_slim_models` —— 断言 `stop_cmd` 已剔除、`backends` 只剩 `port`/`container_name`，且不会改动传入的原 dict
  - `_detect_backend_status` 三态（running/loading/stopped）
  - `_check_launch_safety` 显存/内存门槛
  - `_auto_add_discovered` / `_auto_remove_missing`
- **约束**：mock SSH 时注意——`check_memory_protection` 现在走 `exec_on` 而不是 `ssh_exec`。测试里已有先例（`monkeypatch.setattr("monitor.exec_on", fake_exec_on)`），且 fake 签名必须收 `host_id` 作为首参。

## 3. 环境与验证

用项目自带虚拟环境跑测试，已实测可用：

```bash
cd '/Users/a1-6/AI Shared/repo/spark-monitor'
.venv/bin/python3 -m pytest test_monitor.py -q     # → 47 passed
```

- `.venv` 是完整的：`.venv/bin/python3` 为 3.14.7，内含 paramiko 5.0.0、pytest 9.1.1。
- `AGENTS.md` 里写的裸 `pytest test_monitor.py` 之所以失败，只是因为 `pytest` 不在 PATH 上（系统 `/opt/homebrew/bin/python3` 未装 paramiko/pytest）。激活 venv 或按上面带路径调用即可。
- **别用系统 python 直接 import monitor**，会 `ModuleNotFoundError: paramiko`。

### 本机 shell 有个坑

zsh 函数遮蔽会让 `ls` / `head` / `find` / `git status` 之类报 `_lc`（`command not found`）。绕过办法是加 `command` 前缀，例如 `command git status --porcelain=v1`、`command wc -l monitor.py`。注意 **Glob 工具在 venv 目录下也会返回假的"文件不存在"**——涉及可执行文件是否存在时，用 `command ls` 实测，别信搜索结果。

## 4. 动手前必读的项目约束（摘自 AGENTS.md）

- 所有 SSH 凭据只能来自 `.env`（模板 `.env.example`），**禁止硬编码**。
- SSH 连接统一走 `ssh_utils`（`get_ssh_client()` / `ssh_exec()` / `exec_on()`），不要在脚本里自建连接逻辑——历史上因此产生过绕过状态跟踪的 bug。
- `monitor.py` / `engine_switcher.py` 是**高风险文件**：直接操控远程 Docker 容器和推理进程。改 `launch_cmd` / `stop_cmd` 前必须逐条验证命令安全性，防止容器泄漏或 OOM。
- 远程命令必须设超时，防止阻塞采集线程。
- 状态变更操作必须持锁（`cache_lock` / `models_lock` / `litellm_lock` / `start_lock`）。
- 启动新模型会**自动停止同主机其他模型**（资源独占设计），这是预期行为，不是 bug。
- 代码风格：中文注释、英文标识符、保持精简（项目有内存占用优化史）。
