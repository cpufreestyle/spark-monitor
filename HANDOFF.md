# HANDOFF — Spark Monitor 项目交接

> 交接日期：2026-09-26 · HEAD：`fae94e2` · 本文档已 staged，随下次 commit 入库
> 多主机工作已由仓库所有者于 2026-09-03 从终端提交（本会话内的 commit 尝试当时被 Mimosa 门禁拦截，终端路径已实践验证可行）。

## 1. 已交付并已提交

| Commit | 日期 | 内容 |
|--------|------|------|
| `d621f07` | 09-03 | **feat: 多主机监控支持 (v2.3)** — `config/hosts.json` 主机注册表（spark=primary/nvidia，amd395=amd）；`ssh_utils` 多主机层（`host_exec`/`get_host_client`，凭据按 `<credential_env>_*` 读 `.env`）；monitor 采集与模型操作按主机路由，AMD 用 `rocm-smi` JSON 解析；AMD 主机自动发现模型仅生成 llama.cpp 后端；各主机独立内存保护与端口分配；前端多主机状态卡片；engine_switcher 按主机路由。同一 commit 含存量安全整改（benchmark 端点改环境变量+scheme 校验、告警 webhook 强制 https、LiteLLM api_key 改环境变量、`SPARK_MODELS_CONFIG` 限项目目录、ccswitch 引擎白名单）并**删除过时脚本 `install_sglang.py`**、`.gitignore` 排除 `.mimosa/` 与 `CODELY.md`。测试 43/43 |
| `f45a327` | 09-03 | fix: 修复 `/api/status` 因 hosts 条目缺少 `id` 键而崩溃 — v2.3 引入的 bug：采集结果本就以 host_id 为键，`/api/status` 却再用 `h["id"]` 重建字典（采集条目无 `id` 键 → KeyError）；修法为直接 `dict(cache["hosts"])`。含回归测试 |
| `fae94e2` | 09-13 | fix: 静默 paramiko 内部日志 + 熔断计数半开重置 |

## 2. 平行交接：重构（另一会话，未跟踪文档）

`refactoring-handoff_2026-09-24.md`（工作树未跟踪，未纳入本提交）：三阶段重构计划 **Phase 1（代码质量）与 Phase 2（运行性能）已完成并已提交**（截至 `fae94e2`），**Phase 3（架构拆分）零进度**。接手代码优化者以该文档为起点，其内含核验命令（文档要求接手者先自行跑一遍核验，勿轻信文字）。

## 3. 安全门禁：残余 10 项 findings 的风险接受登记

Mimosa 1.0.3 git 门禁对 commit 报 10 个高危，均为**结构性误报**（检测器对"变量构造的 URL/路径/SQL 参数"一律标红；硬编码端点同样报——违背本仓库「禁止硬编码服务器地址」策略，二者只能取其一）。经最大整改后残余如下（行号按 `d621f07` 时点；`f45a327` 仅改 ~2450 行附近，下列行号在 HEAD 仍有效）：

| # | 位置 | 规则 | 接受理由 |
|---|------|------|----------|
| 1-5 | `scripts/benchmark_vllm_vs_sglang.py:50,75,90,118,128` | SSRF ×5 | 向**环境变量配置的**推理引擎端点发请求，即脚本用途；已加 http(s) scheme 校验 |
| 6 | `monitor.py:218` | 路径穿越 | 写 `MODELS_CONFIG + ".tmp"`（原子写）；`SPARK_MODELS_CONFIG` 已限制在项目目录内 |
| 7 | `monitor.py:813` | SSRF | 向运维自配的 `SPARK_ALERT_WEBHOOK` POST 告警；已强制 https |
| 8 | `monitor.py:924` | 硬编码凭据 | 生成到远程机 `/tmp/litellm_config.yaml` 的 api_key 字段；已改 `SPARK_LITELLM_API_KEY` 环境变量、默认空（本地推理网关无鉴权为原设计） |
| 9-10 | `scripts/setup_ccswitch_dual_engine.py:168,216` | SQL 注入入口 ×2 | 本地 SQLite、`?` 参数化查询 + 入口引擎白名单（vllm/sglang） |

**风险接受声明**：仓库所有者于 2026-09-26 会话中明确选择「接受误报」方案。审计轨迹：Mimosa 深度扫描 `scan-2026-09-02T18-05-20.262Z-c797ee34413c`（10 findings，依赖风险 0），封印 `sha256:b746f7363c4ed95e2d3eafaac4d5f6e6cc06ba46375c634f6220bf6dbbc437a8`。

**门禁机制结论**（本会话逐一排查核实）：门禁是 ZCode **PreToolUse 钩子（matcher: Bash）**，只拦 agent 会话内的命令，非 git 钩子；实现封装于插件加密资产包（`payload/dist/cli.mimosa`），无用户可读改的判定逻辑；`~/.mimosa/finding-ledger/` 为只追加审计台账（`finding_blocked`/`static_fix_verified` 事件），**无"已接受/豁免"状态可写，即 1.0.3 无基线/豁免配置面**；官方深度扫描封印不被门禁采信（其每次 commit 独立重扫）。消除 finding 的唯一途径是代码改到扫描器不再命中。

## 4. 待办：启用 amd395（代码就绪，配置未启用）

1. `.env` 追加（模板见 `.env.example` 末尾）：`SPARK_AMD395_HOST/PORT/USER/PASS`
2. `config/hosts.json`：amd395 条目 `enabled` 改 `true`，核对 `models_dir`（默认 `/home/amd395/models`）与 `llamacpp_path`（默认 `/home/amd395/llama.cpp/build/bin/llama-server`，需该机已装 llama.cpp）
3. 重启服务 → 395 模型目录中的 GGUF 自动发现并注册为 llamacpp 后端模型，面板出现「🖧 多主机状态」双卡片

## 5. 生产服务状态（本机 LaunchAgent）

- 进程 PID 6520，**2026-09-13 09:28:00 启动**，直接运行本仓库 `monitor.py`（Homebrew Python 3.14；路径含空格，plist 内已引号处理）
- `d621f07`、`f45a327`（均 09-03）必然已加载；`fae94e2` 同日（09-13）提交，提交时刻与 09:28 孰先未核实——**建议 kickstart 重启一次确保与 HEAD 一致**：
  ```bash
  launchctl kickstart -k gui/501/com.user.spark-monitor
  ```
- 当前 `/tmp/spark-monitor*.log` 显示 SSH 连接重试（"No existing session"）——DGX 服务器疑似不可达（与 08-27 事件类似），面板离线时先查服务器本身，勿先怀疑代码

## 6. 收尾：最后一步提交

工作树仅剩本文档 staged（其余全部已提交）。在**你的终端**执行：

```bash
cd "/Users/a1-6/AI Shared/repo/spark-monitor" && git commit -m "docs: 项目交接文档 (HANDOFF)"
```

无需 `--no-verify`（门禁只作用于 ZCode 会话内）。`refactoring-handoff_2026-09-24.md` 是否入库由接手人决定。

## 7. 回滚

各 commit 独立，可单独 `git revert`。整体撤销多主机：`git revert d621f07`（注意 `f45a327` 依赖其代码，需一并处理）。
