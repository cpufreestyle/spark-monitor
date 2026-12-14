# Spark-Ops-LoRA — GPU Server Ops Assistant LoRA (based on Inkling-2-Mini)

> **中文版说明见文末** | 基座: [thinkingmachines/Inkling-2-Mini](https://huggingface.co/thinkingmachines/Inkling-2-Mini) (Apache 2.0) | **Current: v5**

## Model Description

A LoRA adapter fine-tuned on **Inkling-2-Mini** (26B-total / 3.5B-active looped MoE) that turns the base model into a **GPU inference server operations assistant**. It answers ops questions with diagnosis + actionable steps: SSH tunnel failures, vLLM/SGLang launch parameters, memory budgeting on unified-memory devices (NVIDIA GB10 class), Docker container triage, unauthorized crypto-miner detection & forensics, LoRA fine-tuning pitfalls, and more.

**Key characteristics:**
- All training data derived from **real production incidents** on a DGX Spark-class device (GPU miner forensics, engine incompatibilities, driver/网络 issues), then manually structured
- Trained with TRL SFTTrainer on a single device; full pipeline scripts included in this repo
- Bilingual capability retained (base model), ops knowledge in Chinese

## Training Details

| Config | Value |
|---|---|
| Base | thinkingmachines/Inkling-2-Mini (NVFP4/MXFP8 checkpoint, dequantized to bf16) |
| Method | LoRA r=16, alpha=32, dropout=0.05, target: attention + gate projections |
| Data | 78 multi-role ops dialogues (Q&A, alert summarization, parameter design, incident retrospective, user-facing phrasing) |
| Framework | TRL SFTTrainer + peft 0.20, transformers 5.24.0, torch 2.14 (CUDA) |
| Schedule | 6 epochs, lr 1e-4 cosine, batch 1 × grad-accum 8, max_length 2048 |
| Hardware | Single NVIDIA GB10 (121G unified memory), ~16 min training |

## Training Progression (5 iterations)

| Version | Data | Loss | Token Accuracy |
|---|---|---|---|
| v1 | 25 | 2.70 | 54.3% |
| v2 | 48 | 2.04 | 59.3% |
| v3 | 58 | 1.87 | 65.2% |
| v4 | 68 (multi-role) | 1.25 | 72.0% |
| **v5 (this)** | **78 (+10 same-day incidents)** | **1.225** | **72.7%** |

v4 lesson: multi-role task diversity yielded larger gains (+6.8 acc pts) than same-format data scaling.
v5 addition: **+10 examples written the same day the incidents occurred** (LoRA→vLLM key remapping, speculative-decoding coexistence, quantization benchmarking, nested-heredoc pitfalls, reasoning-chain token exhaustion) — a "learn it the day you hit it" data flywheel.

## Usage

**Engine support (verified 2026-12-02):**
- **vLLM (source build with Inkling2 architecture)**: full support incl. LoRA adapters and dspark speculative decoding — verified in production. peft-trained adapters need key remapping (`self_attn.{q,k,v,o}_proj.linear` → `attn.{wq_du,wk_dv,wv_dv,wo_ud}`); mapping method and scripts in the repo
- **llama.cpp master**: GGUF quantizations (Q8_K_XL, Q4_K_XL both verified)
- **transformers ≥5.24**: for further training or merging (peft)

```python
# merge or load via peft
from peft import PeftModel
from transformers import AutoModelForImageTextToText, AutoConfig
config = AutoConfig.from_pretrained("thinkingmachines/Inkling-2-Mini")
# choose model class by architectures[0]
```

## Data

`ops_train_public.jsonl` — 78 dialogues (system/user/assistant), sanitized: no real hostnames, account names, internal IPs, or miner/currency names. Conversations cover five categories: SSH channel triage, container/engine startup, GPU & performance, configuration & architecture, security incidents.

## Limitations

- Domain knowledge is specific to single-device unified-memory GPU setups (GB10 class); advice may not transfer to multi-GPU clusters
- Fine-tuned on 78 curated examples — evaluate on your own ops scenarios before production use
- The base model's vision capabilities are retained but were not trained on
- vLLM support requires a source build carrying the Inkling2 architecture (not yet in official vLLM releases)

## Intended Use

Ops assistance for single-node GPU inference servers (setup, triage, security). Not a general assistant replacement; not tested for safety-critical automation.

---

# 中文说明

基于 **Inkling-2-Mini**（26B 总参 / 3.5B 激活的 looped MoE，Apache 2.0）微调的 LoRA 适配器，将基座模型转化为 **GPU 推理服务器运维助手**：SSH 隧道排障、vLLM/SGLang 启动参数、统一内存设备的显存预算、容器诊断、未授权挖矿检测与取证、LoRA 微调踩坑等，回答均包含诊断结论与可执行步骤。

**特点**：全部训练数据来自真实生产事件（DGX Spark 类设备上的挖矿取证、引擎不兼容、网络问题等），人工结构化后使用；五代迭代曲线完整（数据多样化收益 > 同质堆量；v5 加入"当日事件当日入模"飞轮）；训练/推理全链路脚本开源于本仓库。

**引擎支持（2026-12-02 实测）**：vLLM 源码版（含 Inkling2 架构）完整支持 LoRA 挂载 + dspark 投机解码（生产在用；peft 适配器需键名重映射，方法见仓库脚本）；llama.cpp master 的 Q8/Q4 GGUF 均已验证；transformers ≥5.24 可继续训练或合并。

**局限**：领域知识面向单机统一内存 GPU 设备；78 条精选样本，生产使用前请先在自己的场景评估；基座的多模态能力未训练；vLLM 支持需含 Inkling2 架构的源码构建（官方 release 尚未合入）。

**许可**：继承基座 Apache 2.0。数据已脱敏（无真实主机名/账号/内网 IP/矿池名称）。
