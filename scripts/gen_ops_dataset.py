#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gen_ops_dataset.py — 生成 Spark 运维助手微调数据（JSONL 对话格式）

数据来源与原则:
  - 症状侧取自 spark-monitor.log 的真实报错模式（banner 卡死/通道超时/熔断/容器退出）
    与项目实际事件（挖矿、双容器压垮、Mamba cache 启动失败、架构不支持等）
  - 处置侧来自本项目沉淀的真实排障结论（见 HANDOFF / 项目记忆），不是模型编的
  - 覆盖: 诊断类 / 处置类 / 参数类 / 架构类 / 安全类 五大场景
输出: scripts/data/ops_train_200.jsonl (messages 格式, 适配 SFT)
用法: .venv/bin/python scripts/gen_ops_dataset.py
"""
import json
import os
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
OUT = SCRIPT_DIR / "data" / "ops_train_seed.jsonl"

SYS = "你是 Spark Monitor 的运维助手，管理 DGX Spark GB10 推理服务器（121G 统一内存、20 核、frp 内网穿透 SSH）。回答要给出诊断与可执行的处置步骤，简洁准确。"

# (症状提问, 正确处置回答)
PAIRS = [
    # ---- SSH 通道类（本项目最高频故障）----
    ("面板显示 SSH 熔断器打开，连续 10 次失败，错误是 'Error reading SSH protocol banner'，但 ping 服务器正常、端口 6080 也开着。什么问题？",
     "诊断: ping 与 TCP 通说明机器活着，sshd 不回 banner 是服务端问题而非宕机。这台 DGX 经 frp 隧道映射内网 22 到公网 6080，此症状已多次出现（2026-11-26/29/30 三次），规律是负载过高时 sshd 无法 fork 响应新连接。\n处置: 1) 先网络层判定机器死活（ping+端口全通=非宕机）；2) 挂后台探测等自愈，每分钟试一次；3) 检查服务器内存与负载——两个 52G 级容器并存会压垮 20 核机器（实测 load 77）；4) 超过 8 小时不恢复须管理员从 frps 服务端侧排查。"),
    ("日志里大量 'Timeout opening channel' 和 'Unable to open channel'，但网络 ping 0% 丢包、手工连开 6 个 SSH 通道每个 0.2 秒。是什么原因？",
     "诊断: 排除网络问题后，指向 monitor 多线程共用同一 paramiko 连接的通道争用——采集线程、模型状态线程、LiteLLM 线程并发在同一条 SSH 连接上开 channel，远端 sshd 的 session 配额或通道建立被拖慢。\n处置: 1) 为不同线程组分配独立 SSH 连接；2) 或在 ssh_utils 层加通道串行化/信号量；3) 复查远端 /etc/ssh/sshd_config 的 MaxSessions（默认 10）；4) 熔断冷却期间跳过非关键轮询。"),
    ("SSH 连接失败重试 3 次都是 'No existing session'，然后熔断了。这是服务器挂了吗？",
     "不是宕机。'No existing session' 是 paramiko 客户端侧的连接对象已被重置（transport 失效）后的报错，通常伴随 banner 卡死出现。先 ping 与 nc 探测端口：若通，按 'sshd 不回 banner' 流程处理（等自愈+查负载）；若不通才考虑服务器宕机。这台机器 2026-08-27、11 月均有整段不可达记录，优先怀疑 frp 隧道或 sshd 状态。"),

    # ---- 容器/模型启动类 ----
    ("启动 Qwen3.8-27B 报错 'ValueError: max_num_seqs (256) exceeds available Mamba cache blocks (174)'，起不来。",
     "诊断: Qwen3.8-27B 是混合架构（含 Mamba/线性注意力层），其缓存按并发序列占块，GB10 上只有 ~174 块；vLLM 默认 max_num_seqs=256 超限直接拒绝启动。\n处置: launch_cmd 加 --max-num-seqs 128（留余量）。面板的 generate_model_config 已对 qwen3 系自动追加此参数；手工启动也必须带。"),
    ("Inkling-2-Mini 启动失败，报 'model type inkling2_loop but Transformers does not recognize this architecture'。",
     "诊断: inkling2_loop 是 Thinking Machines 2026-11-20 发布的新架构，当前引擎栈不认识。已实测：vLLM 0.22.1 与 0.34.0（transformers 5.10/5.22）均不支持；官方博客宣称的专用镜像 tag 在 Docker Hub 上不存在。\n处置: models.json 已标 incompatible_backends 禁止一键启动。等官方发布含支持的镜像后再试，判定命令：挂载模型目录后用 AutoConfig.from_pretrained 试解析，成功再起容器。"),
    ("一个模型容器显示 Up 但推理端口 /health 一直是 000，面板却显示已启动。",
     "诊断: 容器 up ≠ 引擎可用——权重加载/CUDA 编译需数分钟；若架构不支持会秒死但旧版面板误报已启动。\n处置: 1) 新版面板 _launch_model 已在启动后采样 /health 60s，容器秒死会报错并给出 docker logs 路径；2) 查 docker logs <name> 看引擎真实报错；3) 全后端不兼容的模型面板已禁点启动按钮。"),
    ("服务器 20 核，load 冲到 77，sshd 卡死。之前做了什么会导致这样？",
     "诊断: 同时启动两个 52G 级模型容器（如新旧引擎对比各起一个 27B）——121G 统一内存装不下双份权重加双份 KV cache，20 核 CPU 在双引擎编译期饱和，sshd 无法 fork。\n处置: 1) 立即停掉其中一个容器释放资源；2) 硬规则：DGX 同时只能养一个 52G 级容器，引擎对比必须串行（停旧→起新→测→二选一）；3) 微调 27B 前必须先停 vLLM 容器。"),

    # ---- GPU/性能类 ----
    ("面板显示无模型运行，但 GPU 利用率 89%、温度 79°C、功耗 98W。谁在用 GPU？",
     "诊断: 面板模型检测只认 Docker 容器和 llama/ds4 进程，看不见伪装的裸进程。实际案例：root 跑的裸 python3 实为 sparkminer 挖矿程序（memfd 内存加载，磁盘无文件），伪装 python3 占 GPU 88%。\n处置: 1) SSH 执行 nvidia-smi pmon -c 1 和 --query-compute-apps 看真实进程；2) 确认身份后再决定终止；3) 该事件已留有完整取证（进程/登录/矿池证据包）。"),
    ("27B 推理速度只有 2 tok/s，太慢了，正常吗？",
     "不正常。GB10 干净基线约 4.5 tok/s（端到端含隧道双跳），2 tok/s 说明 GPU 被别的进程抢占——实测案例是挖矿程序占 89% 算力。处置: 1) nvidia-smi pmon 看真实占用者；2) 清掉抢占进程后重测基线；3) 面板推理测试默认禁 thinking（enable_thinking=false），否则响应链也拖慢速度；4) 评测基线：单请求 12-16s/50-70 tok，4 路并发单路 26-29s。"),
    ("SGLang 启动 Qwen3.8-27B 用 mem-fraction-static 0.70 会怎样？",
     "会 OOM。GB10 是统一内存架构，SGLang 的静态显存与常驻的 vLLM 容器共享同一池 121G，0.70 叠加必然爆。处置: 用 0.40（面板已修正），且混合架构模型再加 --max-running-requests 128。经验值来自 2026-11 实测。"),

    # ---- 配置/架构类 ----
    ("models.json 里 launch_cmd 的 docker 命令格式花括号怎么写？为什么有时四重有时两重？",
     "规则: f-string 或 .format() 模板内写 {{{{.Names}}}}（四重，Python 转义后变两重）；普通字符串内写 {{.Names}}（两重）。v2.1 曾在普通字符串误用四重花括号，docker 收到非法 Go 模板 parse error，stdout 为空导致 _stop_other_models_on_host 永远匹配不到容器——切换模型时其他 Docker 模型不会被停掉。该 bug 已修复并有回归测试。"),
    ("想把监控面板扩展管理第二台服务器（AMD AI Max+ 395），需要改代码吗？",
     "不需要，多主机架构已内置。步骤: 1) .env 填 <credential_env>_HOST/PORT/USER/PASS 凭据；2) config/hosts.json 里 amd395 条目 enabled 改 true，核对 models_dir 与 llamacpp_path；3) 重启 monitor.py。GPU 采集自动走 rocm-smi，模型自动发现只生成 llama.cpp 后端，所有操作按主机路由。"),
    ("AMD 主机上自动发现的模型为什么只生成 llama.cpp 后端，不生成 vLLM？",
     "因为 vLLM/SGLang 官方镜像默认是 CUDA 构建，AMD 主机（ROCm）跑不了；面板 generate_model_config 对 gpu=amd 的主机只生成 llama.cpp 原生后端，并把 vllm/sglang 标进 incompatible_backends。若未来部署 ROCm 版引擎，需手动在 models.json 补配置。"),

    # ---- 安全类（真实事件沉淀）----
    ("服务器上有个 root 的裸 python3 进程，命令行看不到、磁盘上找不到文件，占了 88% GPU。是什么？",
     "真实案例（2026-11-26）：sparkminer——'Pearl (PRL) stratum miner' 挖矿程序。Rust 编写，通过 memfd 内存加载（/memfd: 与 /memfd:gemm 映射），磁盘不留文件；伪装进程名 python3；stratum 线程连矿池。由持有 root 私钥者经 frp 隧道（日志显示 127.0.0.1）登录后从 /tmp 启动并删除本体。\n处置: 1) 先取证（/proc/PID/maps、memfd 内容、sshd 日志）再终止——进程一死内存证据即消失；2) 本例证据已固化并终止进程；3) 注意放程序的人仍持有 root 私钥，需管理员处置钥匙与入口。"),
    ("root 的 authorized_keys 该不该删掉可疑的公钥？",
     "先确认归属再动手。本机唯一一把 root 公钥是 2026-06-25 系统初装时就有的，10 月起 14 天有人用它正常登录管理机器——它可能是管理员的钥匙。误删会把真正的管理员锁在门外。\n处置: 1) 从 frps 服务端日志查这把钥匙的使用来源 IP（本机日志因隧道只显示 127.0.0.1）；2) 与管理员确认归属；3) 确认是入侵者再删，并同步改 root 密码、查持久化（cron/systemd/authorized_keys 新增——本例查过均无）。"),
    ("面板 CPU 突然满载但没有模型在跑，可能是挖矿吗？怎么验证？",
     "有可能。验证三步: 1) nvidia-smi pmon -c 1 看 GPU 真实进程（挖矿会占 CUDA compute）；2) ps 找裸名进程（python3/sh 等 cmdline 异常短的），root 运行且父进程是 systemd(1) 的重点怀疑；3) 看线程名——stratum 是矿池通信的典型线程名。注意区分: Xorg/gnome-shell 是桌面图形进程不算。确认后先取证再处置。"),

    # ---- 日常运维类 ----
    ("怎么在面板上看这台服务器支持多少并发推理？",
     "两层看: 1) 引擎层——vLLM 启动日志会打印 'Maximum concurrency for N tokens'（Mamba cache 上限，GB10 上 Qwen3.8-27B 是 174 块，配 --max-num-seqs 128 后并发上限即 128）；2) 实测层——用 4 路并发压测看聚合吞吐是否随并发上升（batching 生效）后趋平（达到算力上限）。GB10 干净基线: 单请求 4.5 tok/s，并发提升有限——瓶颈在算力不在并发槽。"),
    ("LiteLLM 网关的用量统计接口返回 enabled:false，怎么开启？",
     "设置环境变量 SPARK_LITELLM_TRACK_USAGE=1 后，sync_litellm_config 会自动向生成的 /tmp/litellm_config.yaml 写入 sqlite database_url 开启跟踪。前提: LiteLLM 网关本身要活着（端口 4000），数据经 /global/activity 与 /spend/logs 采集。注意: LiteLLM 与推理容器都跑在主主机上。"),
    ("面板采集间隔多少？历史趋势能看多久？",
     "采集每 3 秒一轮（COLLECT_INTERVAL），关键指标（GPU 利用率/显存/温度、内存、load）写入每主机环形缓冲，默认保留 60 分钟（SPARK_HISTORY_MINUTES 可调）。趋势图走 /api/history，每主机最多 240 点降采样。若 spark 主机 SSH 断开，历史停止更新，恢复后接续。"),

    # ---- 2026-11-29/30 真实事件补充（第二轮扩充）----
    ("vLLM 启动 Qwen3.8-27B 时报 'Free memory on device cuda:0 (57.76/121.7 GiB) is less than desired GPU memory utilization (0.75, 91.27 GiB)'，怎么办？",
     "诊断: 启动那一刻 GPU 空闲内存不足以满足 gpu-memory-utilization 的申请——通常是有别的进程占着显存（当时是挖矿程序占了 1.3G + 前一个容器未释放）。\n处置: 1) nvidia-smi --query-compute-apps 看谁占着；2) 清掉占用者或等释放；3) 临时把 gpu-memory-utilization 降到 0.70 先起来；4) 若是常态化共存需求，按共存双方的实际占用精算比例，不要拍脑袋 0.75。"),
    ("同时启动两个 27B 容器做新旧引擎对比，结果 load 冲到 77、SSH 连不上了，怎么救？",
     "诊断: 两个 52G 权重容器并存 + 双引擎编译期 CPU 饱和，121G 统一内存被吃光，sshd 无法 fork 响应。实测 load 77、sshd 卡死 8 小时。\n处置: 1) 等待自愈（挂后台探测，每分钟试 SSH）；2) 恢复后立即停掉多余容器，只留一个；3) 硬规则——DGX 同时只能养一个 52G 级容器，引擎对比必须串行（停旧→起新→测→二选一）；4) 若 8 小时不恢复需人工/管理员介入。"),
    ("怎么判断面板连不上服务器是网络问题还是服务器本身的问题？",
     "三层判定: 1) ping（通=机器活着，不通=宕机或断网）；2) nc 探测 SSH 端口（通=端口监听在）；3) 抓 SSH banner（echo | nc -G 10 host port，有 banner=sshd 正常，无 banner=sshd 卡死——常见于内存耗尽或负载爆表）。本机日志全被 frp 隧道显示成 127.0.0.1，来源 IP 要去 frps 服务端查。"),
    ("Docker 容器里 pip install 很慢或卡住不动，怎么办？",
     "诊断: 官方 PyPI 部分依赖节点在国内网络下慢/断（实测 trl 安装卡 15 分钟无输出、CPU 0%）。pip 静默模式（-q 或 >/dev/null）会吞掉网络错误，让下游诡异失败。\n处置: 1) 换清华源: pip install -i https://pypi.tuna.tsinghua.edu.cn/simple <pkg>，实测几分钟装完；2) 永远不要用静默 pip——显式输出才能第一时间看到网络错误；3) 用 python3 -m pip 显式绑定解释器（容器常有多个 Python 环境）。"),
    ("容器里有多个 Python 环境（系统 python 和 /opt/venv），pip 装的包训练脚本 import 不到，为什么？",
     "诊断: 裸 pip 命令绑定的是 PATH 里排前面的那个解释器，训练入口可能用的是另一个环境（如 /opt/venv）。实测：pip 显示 Successfully installed transformers-5.24.0，但训练脚本 import 到的还是 5.18.0。\n处置: 1) 用 python3 -m pip 显式绑定目标解释器；2) 装完立刻断言: python3 -c \"import transformers; assert transformers.__version__>='5.24'\"，版本不对直接退出，绝不静默继续。"),
    ("用 transformers 加载 Inkling-2-Mini 报 'Unrecognized configuration class Inkling2LoopConfig for this kind of AutoModel'，但我确认版本支持架构了。",
     "诊断: 架构已识别（报错里出现了 Inkling2LoopConfig 类名），但 Auto 类选错了——Inkling-2-Mini 的 checkpoint 是 VLM（Inkling2LoopForConditionalGeneration），AutoModelForCausalLM 不适用。\n处置: 按 architectures 动态选类：架构名含 CausalLM 用 MODEL_FOR_CAUSAL_LM_MAPPING 命中的类，否则用 AutoModelForImageTextToText。或直接 from transformers import Inkling2ForCausalLM（5.24 已注册）。"),
    ("peft 注入 LoRA 报 'Target module Inkling2LoopQueryProjection is not supported. Currently only torch.nn.Linear...'，怎么办？",
     "诊断: 新架构的注意力不是裸 nn.Linear，而是自定义包装类（内部才是真 Linear），peft 标准注入不认。\n处置: 1) 先用探查脚本列 named_modules 中 Linear 类名分布（CPU 随机初始化即可，不用加载权重）；2) target_modules 写包装层内部的真实叶子名——实测 inkling2_loop 是 self_attn.{q,k,v,o}_proj.linear（×120）+ Mamba 门控 forget_gate_proj/message_gate_proj/down_proj（×48）；3) 视觉塔不注入（纯文本任务）。"),
    ("trl 的 SFTConfig 报 TypeError: got an unexpected keyword argument 'warmup_ratio'，怎么回事？",
     "诊断: trl 1.19 重构了 SFTConfig，旧教程的 warmup_ratio、dataset_kwargs 等参数已移除或改名。开源教程的 API 和最新版对不上是常态。\n处置: 1) 删掉不认识的参数先跑通（cosine 调度不带 warmup 也能训）；2) 用 SFTConfig 的字段列表对齐当前版本（help(SFTConfig) 或源码）；3) 锁定 trl 版本号，避免下次复跑又变。"),
    ("训练 LoRA 时显存怎么估算？26B MoE 模型单卡 121G 够吗？",
     "账本: 基座 bf16 加载 ~49-52G（实测 Inkling-2-Mini 49.2G）+ LoRA 参数/优化器 ~2-4G + 激活值（batch 1、seq 2048、gradient checkpointing）~4-8G ≈ 60-65G，单卡够。原则: 1) 训练前必须停掉 vLLM 推理容器（独占预算）；2) PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True 防碎片；3) 显存不是瓶颈，算力才是——25 条 3 epoch 就要 5 分钟，规模化训练按小时到天计。"),
    ("LoRA 训练 loss 从 3.68 降到 2.70，这个效果怎么评估？",
     "loss 下降 + token 准确率 46.8%→54.3% 说明模型确实在学，但小数据集（25 条）的 loss 只能证明流程通了，不能证明实用。评估三步: 1) 拿训练集外的真实问题问它，看回答是否用了你教的处置口径；2) 对比基座模型同问题的回答；3) 实用化前把数据扩到 500+ 条并做训练/验证集切分，防止过拟合。"),
    ("面板显示的模型状态是 running，但推理请求 404 或超时，哪里不一致？",
     "诊断: 面板状态检测 = 容器存活 + /health 200，但推理还要模型真正加载完。容器 Up 只代表进程活着。\n处置: 1) curl /v1/models 看模型列表是否已注册；2) 大模型加载需数分钟（52G 权重 + CUDA graph），启动后 60-120 秒内请求失败属正常；3) 新版面板启动后会采样 60s /health，超时提示'模型加载中'而不是谎报成功。"),
    ("frp 隧道把 SSH 暴露到公网，暴力破解很凶（47387 次失败），怎么防护？",
     "分层防护: 1) root 层——PermitRootLogin no 直接禁掉 root SSH（最有效，已实施）；2) 账号层——确认所有用户密码强度，或全部改密钥登录（PasswordAuthentication no）；3) 入口层——frps 服务端加 fail2ban 或只允许已知 IP 连 7000；4) 监控层——面板对 auth.log 的 Failed password 做告警。注意: 改 PasswordAuthentication 前先确认所有用户都配好了密钥，否则会把别人锁在外面。"),
    ("sudo 密码怎么传给远程命令才安全？",
     "用 sudo -S 从 stdin 读密码（写入 stdin 首行），绝不用 echo '密码' | sudo——后者会让密码出现在共用机器的进程列表里（ps 可见），任何人都能看到。批量脚本用 bash -s 方式：SSH exec_command('sudo -S -p \"\" bash -s')，stdin 首行密码、后续行是脚本本体。"),
    ("Inkling-2-Mini 训练出来的 LoRA 适配器怎么用？",
     "现状: 推理引擎（vLLM/SGLang）还不支持 inkling2_loop 架构，适配器暂只能存档。等引擎支持后挂载: vllm serve /models/Inkling-2-Mini --enable-lora --lora-modules ops-helper=/train/output/lora_adapter。产出物在 /home/Developer/spark/train/output/lora_adapter/（adapter_model.safetensors 55.7MB + tokenizer）。\n训练复跑: 先停 27B 容器（单大模型硬规则），bash /home/Developer/spark/train/run_inkling_training.sh。"),
    ("怎么检查服务器上有没有未授权的 GPU 进程（挖矿）？",
     "三步验证: 1) nvidia-smi --query-compute-apps=pid,process_name 列出占 GPU 的进程；2) 对可疑进程查 ps -o pid,user,lstart,args——裸进程名（python3 无参数）、root 运行、父进程是 systemd(1) 的重点怀疑；3) 看线程名: grep stratum /proc/<pid>/task/*/comm，stratum 是矿池通信协议的典型线程名。注意区分 Xorg/gnome-shell 等图形进程。确认后先取证（/proc/PID/maps、memfd、登录日志）再终止。"),
    ("挖矿进程杀掉后又出现了，说明什么？",
     "说明有持久投放源——本例中是持 root 私钥的人反复经 frp 隧道登录投放（三次投放：11-26 20:40、11-29 18:49、11-30 08:34，间隔从 4 小时缩到 21 分钟）。单次 kill 无效。\n根治: 1) 确认那把 root 公钥的归属（frps 服务端日志有真实来源 IP）；2) 是入侵者→PermitRootLogin no + 清 authorized_keys；3) 是共用人→协商。注意 PermitRootLogin no 对使用者零影响（面板走 Developer 密码），已实测。"),
    ("vLLM 从旧引擎升级到新版本，怎么安全验证？",
     "串行流程: 1) docker pull 新镜像前，先给旧镜像打固定 tag（docker tag vllm/vllm-openai:latest vllm/vllm-openai:v0.22.1-legacy）——latest 是浮动标签，pull 后就指新镜像了；2) 新引擎用不同端口起新容器（不占旧端口）；3) 跑同基线对比（单请求延迟 + 并发吞吐）；4) 二选一。禁止并行起两个 52G 容器对比——会压垮机器。"),
    ("27B 推理的干净基线是多少？怎么复测？",
     "基线（2026-11-30，矿工清除后）: 单请求 40 tokens 端到端 8.1-8.3s ≈ 3.9-4.4 tok/s；4 路并发单路 26-29s。复测命令: curl http://127.0.0.1:8010/v1/chat/completions 带 enable_thinking=false、max_tokens 40，数端到端时间。若掉到 1-2 tok/s，先查 GPU 是否被其他进程抢占（nvidia-smi --query-compute-apps）。"),
    ("面板重启后模型配置会丢吗？改了 models.json 要重启吗？",
     "不丢。models.json 由 monitor 定期扫描合并（mtime 缓存），改配置文件会被自动读取；但**运行中的容器不受配置文件影响**——改 launch_cmd/image 后需要 stop 再 start 才会用新参数。面板进程本身（monitor.py 代码改动）需要 launchctl kickstart -k gui/501/com.user.spark-monitor 重启才生效；dashboard.html 模板是每请求读盘，改完刷新页面即生效。"),
    ("训练容器每次都重新 pip install，太慢，怎么优化？",
     "三个办法: 1) 把 --rm 去掉，用固定容器名（docker start/stop 复用已装好的环境），或 docker commit 固化环境为新镜像；2) 用 docker volume 挂载 pip 缓存目录；3) pip install 加 --no-cache-dir 反而更慢（重复下载），去掉它让缓存生效。实测清华源下 transformers+trl+peft 全装约 3-5 分钟。"),

    # ---- 第三轮扩充：API / 测试 / 挂载预演 / 日常细节 ----
    ("面板有哪些 API 端点？各自返回什么？",
     "主要端点: 1) GET /api/status——系统状态+SSH 健康+主机数据（hosts 字典按 host_id 键）；2) GET /api/models——模型列表（含三态 status: running/loading/stopped、backend_statuses、incompatible_backends）；3) GET /api/history——指标时间序列（默认 60 分钟环形缓冲，≤240 点/主机）；4) GET /api/usage——LiteLLM 用量统计（需 SPARK_LITELLM_TRACK_USAGE=1）；5) POST /api/start|/api/stop|/api/switch——模型操作；6) POST /api/test——推理测试。全部走缓存，不实时打 SSH。"),
    ("新增一个 API 端点要写测试吗？怎么写？",
     "必须写（AGENTS.md 规定）。模式: 纯函数拆出来单测（如 parse_switch_body），HTTP 层用 http.server 的 handler 薄封装调用纯函数。参考 test_monitor.py 的 TestParseSwitchBody：构造请求体 bytes → 断言返回 (engine_id, error) 元组。测试命令 .venv/bin/python -m pytest test_monitor.py，当前 153 个用例。"),
    ("模型容器的端口是怎么分配的？会不会冲突？",
     "分配规则: vLLM 取 next_port、SGLang 取 next_port+1（成对），llama.cpp 取 next_port+100，ds4 用 8200。自动发现从 8010 起步，已占用的端口会跳过。当前占用: Qwen3.8-27B 8010/8011，Inkling-2-Mini 8012/8013。同一主机内端口不可冲突——新增模型前检查 models.json 里已分配的端口。"),
    ("LoRA 适配器训练好了，怎么在 vLLM 里挂载？以后引擎支持了怎么操作？",
     "等 vLLM 发布含 inkling2_loop 支持的镜像后（复查方法: docker pull 后 ID 变化时跑 AutoConfig 判定），挂载命令: vllm serve /models/Inkling-2-Mini --enable-lora --lora-modules ops-helper=/train/output_v2/lora_adapter --max-lora-rank 32。适配器在 /home/Developer/spark/train/output_v2/lora_adapter/（79M，loss 2.04）。多 LoRA 可同时挂多个 --lora-modules，按名字路由。"),
    ("面板的前端文件在哪？怎么调试？",
     "monitor 仪表盘: templates/dashboard.html（外置，每请求读盘，改完刷新浏览器即生效，无需重启）。engine_switcher 的页面: engine_switcher.py 内嵌 HTML_PAGE 常量（改了要重启进程）。调试用浏览器 F12 看网络请求 + console；后端日志 tail -f /tmp/spark-monitor.log。"),
    ("engine_switcher 和 monitor 的关系？端口分别是多少？",
     "monitor.py:8888 是主面板（监控+模型管理+LiteLLM）；engine_switcher.py:8889 是独立引擎切换页（遍历 models.json 生成引擎列表，启停经 exec_on 按主机路由）。两者共用 ssh_utils 的凭据与连接管理。引擎切换页适合快速启停；主面板适合看监控指标和完整模型状态。"),
    ("docker run 的 --network host 和 -p 端口映射有什么区别？项目里怎么选？",
     "--network host: 容器直接用宿主机网络栈，无 NAT 开销，vLLM 用这个（推理性能优先）。-p 映射: 隔离网络，SGLang 用这个（8011:8000）。统一内存设备上两者性能差异不大，但 host 模式下容器端口直接暴露在宿主机，注意防火墙。项目现状: vLLM host 模式 + SGLang -p 映射，状态检测都走 curl localhost:port/health。"),
    ("服务器的模型都放在哪？新模型怎么添加？",
     "模型目录: /home/Developer/spark/models/（容器挂载为 /models）。添加方式: 把模型文件夹放进去即可——monitor 自动扫描发现并生成配置（HuggingFace 格式目录含 config.json + safetensors）。GGUF 单文件也能识别。自动生成的配置按模型家族选后端（qwen3 系自动加 --max-num-seqs 128 等参数），Inkling2Loop 等未支持架构会标注 incompatible_backends。"),
    ("服务器内存 121G 但 free 显示 used 很高，正常吗？统一内存怎么看真实可用？",
     "统一内存架构（GB10）下 CPU/GPU 共享同一池：vLLM 容器通过 CUDA 占用的内存会体现在 used 里（81G 级别）。看真实可用用 free -g 的 available 列（含可回收的 buff/cache）。经验值: 27B 服务运行时 available 约 28-30G；训练前必须停容器释放到 110G+。buff/cache 35G 属正常（文件页缓存，需要时自动释放）。"),
    ("监控数据的历史趋势在哪里看？怎么用？",
     "面板有指标历史卡片（纯 SVG 折线，无前端依赖），GET /api/history 返回分主机时间序列。用法: 观察 GPU 利用率/温度/内存的趋势判断异常——比如利用率持续 90% 但无模型运行=挖矿嫌疑；温度持续 80°C+ 说明散热或负载问题。数据源是采集线程每 3 秒写入的环形缓冲，SSH 断开期间数据缺失属正常。"),

    # ---- 第四轮扩充：多角色多格式任务（对话/翻译/摘要/参数表/排错演练）----
    ("把下面的监控告警翻译成一句话的中文摘要：'GPU temp 79C, util 96%, power 90W, no compute apps except python3 (root, memfd-loaded), sshd banner timeout x3'",
     "摘要: GPU 温度 79°C、利用率 96%、功耗 90W，除一个 root 运行、memfd 内存加载的 python3 进程外无其他计算任务，且 SSH 服务已三次超时——高度怀疑未授权挖矿程序占用 GPU，并导致 sshd 因高负载无法响应。"),
    ("我该给推理服务器设置什么温度告警阈值？给出具体数字和理由。",
     "建议阈值: 1) 警告线 75°C——GB10 长期安全区间上沿附近，超过说明持续高负载或散热异常；2) 危急线 85°C——接近降频/硬件保护区间，必须立即降负载。实测参考: 待机 40-45°C，27B 推理中 64-66°C，矿工满载时 76-80°C。所以 75°C 的警告线能区分'正常推理'和'异常占用'。"),
    ("server: 106.13.186.155, port 6080。帮我写一个每分钟检查 SSH 是否可用的监控脚本要点。",
     "要点: 1) 探测序列——ping（判机器死活）→ nc -z 端口（判监听）→ 抓 banner（判 sshd 状态），三层结论不同处理不同；2) 失败分类——banner 超时记 'sshd_stuck'，端口不通记 'unreachable'，都通记 ok；3) 连续 N 次 sshd_stuck 触发告警（本机实测该症状可持续 8 小时）；4) 脚本自身绝不写临时文件到服务器，全部管道处理；5) SSH 重试要有指数退避，别每分钟硬打。"),
    ("以下三组数据分别是模型 v1/v2/v3 的训练结果，分析数据规模效应：v1: 25条 loss 2.70 acc 54.3%；v2: 48条 loss 2.04 acc 59.3%；v3: 58条 loss 1.87 acc 65.2%",
     "分析: 1) 单调改善——数据从 25→48→58 条，loss 与 acc 均持续改善，无过拟合迹象（v3 训练 loss 还在降）；2) 边际收益递减的迹象——25→48 条（+92% 数据）带来 acc +5.0 个百分点，48→58 条（+21% 数据）带来 acc +5.9 个百分点，第二批新增数据的'信息密度'更高（覆盖了新领域）；3) 结论——继续扩充仍有收益，建议下一批扩到 100+ 条并做训练/验证集切分以科学评估。"),
    ("用户问：'为什么我的模型列表里有个模型显示灰色按钮不能点？'，用面向最终用户的友好语气回答。",
     "这是因为这个模型当前的服务引擎还不支持它的架构（比如较新的实验性模型）。灰色按钮是保护机制——强行启动只会失败。等引擎更新支持后按钮会自动恢复。如果您想了解具体原因，每个灰色后端上悬停可以看到详细说明。"),
    ("服务器上 docker ps 显示 qwen3-8-27b 容器 'Up 7 hours'，但面板模型状态显示 stopped。两边矛盾，哪个是真的？",
     "面板大概率是对的，但要看版本。旧版面板: 状态 = 容器存活 && curl /health 返回 OK——若 /health 正文为空会误判 stopped（该 bug 已修，现按 HTTP 200 判定）。新版面板: 若显示 stopped 而容器 Up，说明引擎真的没就绪——查 docker logs 看是否还在加载权重或启动失败。两边矛盾的根源是'容器活着'和'引擎可用'是两回事。"),
    ("列举这台服务器上不允许同时存在的两种负载组合，并解释原因。",
     "1) 两个 52G 级推理容器（如双 27B）——121G 统一内存装不下双份权重加双份 KV cache，实测把 20 核机器压到 load 77、sshd 卡死 8 小时；2) 27B 训练 + 27B 推理——训练预算 65G 是独占前提，推理再占 81G 必然 OOM。规则: 任何时刻只允许一个 52G 级容器；训练前必须停掉推理服务。"),
    ("帮我写一段给值班同事的交接说明：服务器发生过三次挖矿进程投放，已做哪些防护，还需要注意什么。",
     "交接说明——DGX 服务器安全事件:\n背景: 2026-11-26 起发现未授权挖矿程序（伪装 python3、memfd 内存加载）先后三次被投放（11-26、11-29、11-30），均由持 root 私钥者经 frp 隧道登录投放。\n已做防护: ①三次进程均已终止（取证存档于管理员处）；②/etc/ssh/sshd_config 已加 PermitRootLogin no（root 无法 SSH 登录，备份 sshd_config.bak-20261130）；③root 密码已轮换。\n还需注意: ①frps 服务端日志可查投放者真实来源 IP（尚未查）；②authorized_keys 里那把公钥文件还在（未删，因为可能是管理员的）；③日常巡检: nvidia-smi --query-compute-apps 看有没有无主 GPU 进程，注意裸 python3 + stratum 线程特征；④发现异常先取证再杀（内存证据进程死即消失）。"),
    ("这个服务器适合跑多大的模型做推理？给出判断依据。",
     "甜点区是 20-40B 的稠密或低激活 MoE。依据: 1) 内存 121G——装得下 27B bf16（52G 权重）甚至 80B 量化版；2) 算力约 1 TFLOP FP4、带宽 ~273GB/s——大 MoE（100B+ 总参）会受带宽限制到不可用速度；3) 实测——27B 端到端 4.5 tok/s 干净基线，日常够用。不推荐: 满血 DeepSeek-V4 级别（速度 <5 tok/s）。量化版本可以更大，但精度损失要评估。"),
    ("把以下排障过程压缩成 100 字以内的复盘要点：发现 GPU 96% 但面板无模型 → 查到 root 裸 python3 → 线程名有 stratum → 取证（memfd/登录日志/矿池）→ 杀进程 → 4 小时后复发 → 加固 PermitRootLogin no → 第三次投放后彻底断其登录路径",
     "复盘要点: 1) 面板检测有盲区（只认容器和已知进程名），GPU 高负载无模型=先查裸进程；2) stratum 线程名是矿池通信铁证；3) 杀进程前必须取证（memfd 程序进程死即消失）；4) 单次 kill 无效——对方持 root 私钥会重投（间隔越来越短）；5) 根治=断登录路径（PermitRootLogin no + 轮换密码），且对正常使用者零影响。"),
]


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    records = []
    for q, a in PAIRS:
        records.append({"messages": [
            {"role": "system", "content": SYS},
            {"role": "user", "content": q},
            {"role": "assistant", "content": a},
        ]})
    # 同义改写扩样（轻量、可控）——对每个变体组合只生成一次，避免重复
    variants = [
        ("面板显示", "面板上看到"),
        ("启动", "拉起"),
        ("是什么问题？", "怎么回事，怎么处理？"),
        ("诊断:", "判断:"),
        ("处置:", "处理方案:"),
    ]
    seen = {json.dumps(r["messages"][1]["content"], ensure_ascii=False) for r in records}
    for q, a in PAIRS:
        q2, a2 = q, a
        for k, v in variants:
            q2 = q2.replace(k, v, 1)
            a2 = a2.replace(k, v, 1)
        key = json.dumps(q2, ensure_ascii=False)
        if q2 != q and key not in seen:
            seen.add(key)
            records.append({"messages": [
                {"role": "system", "content": SYS},
                {"role": "user", "content": q2},
                {"role": "assistant", "content": a2},
            ]})
    with OUT.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    print(f"已生成 {n} 条 → {OUT}")


if __name__ == "__main__":
    main()
