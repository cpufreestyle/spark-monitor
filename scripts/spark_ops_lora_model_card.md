# Spark-Ops-LoRA — GPU Server Ops Assistant LoRA (based on Inkling-2-Mini)

> **中文版说明见文末** | 基座: [thinkingmachines/Inkling-2-Mini](https://huggingface.co/thinkingmachines/Inkling-2-Mini) (Apache 2.0)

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
| Data | 68 multi-role ops dialogues (Q&A, alert summarization, parameter design, incident retrospective, user-facing phrasing) |
| Framework | TRL SFTTrainer + peft 0.20, transformers 5.24.0, torch 2.14 (CUDA) |
| Schedule | 6 epochs, lr 1e-4 cosine, batch 1 × grad-accum 8, max_length 2048 |
| Hardware | Single NVIDIA GB10 (121G unified memory), ~15 min training |

## Training Progression (4 iterations)

| Version | Data | Loss | Token Accuracy |
|---|---|---|---|
| v1 | 25 | 2.70 | 54.3% |
| v2 | 48 | 2.04 | 59.3% |
| v3 | 58 | 1.87 | 65.2% |
| **v4 (this)** | **68 (multi-role)** | **1.25** | **72.0%** |

Multi-role task diversity (alert summarization, parameter design, incident retrospectives, user-facing phrasing) yielded larger gains (+6.8 acc pts) than same-format data scaling (+5.0 pts for +92% data).

## Usage

⚠️ **Engine requirement**: inference requires a runtime supporting the `inkling2_loop` architecture. As of 2026-12-01, verified working with **llama.cpp master (GGUF Q8_K_XL)**. vLLM/SGLang do not yet support it. The LoRA adapter itself targets transformers ≥5.24 for further training or merging.

```python
# merge or load via peft
from peft import PeftModel
from transformers import AutoModelForImageTextToText, AutoConfig
config = AutoConfig.from_pretrained("thinkingmachines/Inkling-2-Mini")
# choose model class by architectures[0]
```

## Data

`ops_train_public.jsonl` — 68 dialogues (system/user/assistant), sanitized: no real hostnames, account names, internal IPs, or miner/currency names. Conversations cover five categories: SSH channel triage, container/engine startup, GPU & performance, configuration & architecture, security incidents.

## Limitations

- Domain knowledge is specific to single-device unified-memory GPU setups (GB10 class); advice may not transfer to multi-GPU clusters
- Fine-tuned on 68 curated examples — evaluate on your own ops scenarios before production use
- The base model's vision capabilities are retained but were not trained on
- Inference engines supporting `inkling2_loop` are still emerging (llama.cpp master verified; vLLM pending)

## Intended Use

Ops assistance for single-node GPU inference servers (setup, triage, security). Not a general assistant replacement; not tested for safety-critical automation.

---

# 中文说明

基于 **Inkling-2-Mini**（26B 总参 / 3.5B 激活的 looped MoE，Apache 2.0）微调的 LoRA 适配器，将基座模型转化为 **GPU 推理服务器运维助手**：SSH 隧道排障、vLLM/SGLang 启动参数、统一内存设备的显存预算、容器诊断、未授权挖矿检测与取证、LoRA 微调踩坑等，回答均包含诊断结论与可执行步骤。

**特点**：全部训练数据来自真实生产事件（DGX Spark 类设备上的挖矿取证、引擎不兼容、网络问题等），人工结构化后使用；四代迭代曲线完整（数据多样化带来的收益大于同质数据堆量）；训练/推理全链路脚本开源于本仓库。

**局限**：领域知识面向单机统一内存 GPU 设备；68 条精选样本，生产使用前请先在自己的场景评估；基座的多模态能力未训练；推理引擎对 `inkling2_loop` 的支持仍在完善中（llama.cpp master 已验证）。

**许可**：继承基座 Apache 2.0。数据已脱敏（无真实主机名/账号/内网 IP/矿池名称）。
