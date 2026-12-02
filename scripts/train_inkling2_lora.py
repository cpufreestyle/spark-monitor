#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
train_inkling2_lora.py — Inkling-2-Mini 单卡 QLoRA/LoRA 微调（TRL SFTTrainer）

运行环境: nvcr.io/nvidia/nemo-automodel:26.10.00 + pip 升级 transformers>=5.24 + trl + peft
          （见 prepare_env.sh；官方容器提供 torch 2.14 + CUDA 13 基座）

用法:
  python3 train_inkling2_lora.py \
    --model /models/Inkling-2-Mini \
    --data /train/ops_train.jsonl \
    --out /train/output

注意:
  - 显存预算 ~65-75G（bf16 基座 52G + LoRA/优化器 + 激活），先 nvidia-smi 确认空闲
  - 产出为 LoRA 适配器；当前无推理引擎支持 inkling2_loop，适配器暂只能存档
"""
import argparse
import json
import os

import torch
from datasets import Dataset
from peft import LoraConfig
from transformers import AutoModelForCausalLM, AutoTokenizer
from trl import SFTConfig, SFTTrainer


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", default="/train/output")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--lora-r", type=int, default=16)
    args = ap.parse_args()

    print("== 环境 ==")
    print("torch:", torch.__version__, "| cuda:", torch.cuda.is_available())
    import transformers
    print("transformers:", transformers.__version__)

    # 数据: messages JSONL → Dataset
    rows = []
    with open(args.data, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    ds = Dataset.from_list(rows)
    print(f"数据: {len(ds)} 条")

    tok = AutoTokenizer.from_pretrained(args.model, trust_remote_code=True)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token

    print("== 加载基座（bf16，NVFP4/MXFP8 由 transformers 自动解包）==")
    # Inkling-2-Mini checkpoint 是 VLM（Inkling2LoopForConditionalGeneration），
    # AutoModelForCausalLM 不认；按官方文本配方用 Inkling2ForCausalLM（模型自带文本分支）。
    # 动态解析，兼容未来 text-only 权重。
    from transformers import AutoConfig
    cfg_model = AutoConfig.from_pretrained(args.model, trust_remote_code=True)
    arch0 = cfg_model.architectures[0] if getattr(cfg_model, "architectures", None) else ""
    print("架构:", arch0)
    if "CausalLM" in arch0:
        from transformers import Inkling2ForCausalLM as ModelCls  # 5.24 已注册
        model = ModelCls.from_pretrained(
            args.model, torch_dtype=torch.bfloat16, trust_remote_code=True, device_map="cuda:0")
    else:
        from transformers import AutoModelForImageTextToText
        model = AutoModelForImageTextToText.from_pretrained(
            args.model, torch_dtype=torch.bfloat16, trust_remote_code=True, device_map="cuda:0")
    print("基座就位。显存占用(GiB):", round(torch.cuda.memory_allocated() / 2**30, 1))

    # LoRA 目标（2026-11-30 探查实测，见 scripts/probe_inkling_modules.py）:
    # 语言层注意力包装在自定义类里，真正的 Linear 叶子名是 "linear"（x120，含 q/k/v/o）；
    # Mamba 风格门控是 forget_gate_proj / message_gate_proj / down_proj（x48 各）；
    # gate_proj / sink_proj x24。不加 lm_head，排除 vision tower（其 q_proj/k_proj/v_proj
    # 会被 "linear" 后缀误伤吗？不会——vision 塔用的是裸 nn.Linear 且叶子名是标准名）。
    lora = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_r * 2,
        target_modules=[
            "self_attn.q_proj.linear", "self_attn.k_proj.linear",
            "self_attn.v_proj.linear", "self_attn.o_proj.linear",
            "forget_gate_proj", "message_gate_proj", "down_proj",
        ],
        lora_dropout=0.05,
        task_type="CAUSAL_LM",
    )

    cfg = SFTConfig(
        output_dir=args.out,
        num_train_epochs=args.epochs,
        per_device_train_batch_size=1,
        gradient_accumulation_steps=8,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        logging_steps=1,
        save_strategy="epoch",
        bf16=True,
        max_length=2048,
        gradient_checkpointing=True,
        report_to=[],
    )

    trainer = SFTTrainer(
        model=model,
        args=cfg,
        train_dataset=ds,
        processing_class=tok,
        peft_config=lora,
    )

    print("== 开始训练 ==")
    trainer.train()
    trainer.save_model(os.path.join(args.out, "lora_adapter"))
    tok.save_pretrained(os.path.join(args.out, "lora_adapter"))
    print(f"== 完成。LoRA 适配器: {args.out}/lora_adapter ==")


if __name__ == "__main__":
    main()
