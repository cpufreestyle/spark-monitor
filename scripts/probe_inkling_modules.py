#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_inkling_modules.py — 列出 Inkling2 模型中可被 LoRA 注入的模块（CPU 探查，不加载权重）"""
import collections
from transformers import AutoConfig
from transformers.models.auto.modeling_auto import (
    MODEL_FOR_CAUSAL_LM_MAPPING,
    MODEL_FOR_IMAGE_TEXT_TO_TEXT_MAPPING,
)

cfg = AutoConfig.from_pretrained("/models/Inkling-2-Mini")
arch = getattr(cfg, "architectures", ["?"])[0]
print("model_type:", cfg.model_type, "| architecture:", arch)

# 经官方映射表拿正确的模型类（不手动 import 顶层符号）
causal_cls = MODEL_FOR_CAUSAL_LM_MAPPING.get(cfg.__class__, None)
vlm_cls = MODEL_FOR_IMAGE_TEXT_TO_TEXT_MAPPING.get(cfg.__class__, None)
print("CAUSAL_LM 映射命中:", causal_cls.__name__ if causal_cls else None)
print("IMAGE_TEXT_TO_TEXT 映射命中:", vlm_cls.__name__ if vlm_cls else None)

model_cls = causal_cls or vlm_cls
assert model_cls is not None, "两种映射都未命中，需人工确认模型类"
m = model_cls(cfg)  # 随机初始化，仅看结构

c = collections.Counter()
samples = {}
for n, mod in m.named_modules():
    cls = type(mod).__name__
    leaf = n.split(".")[-1]
    if "Linear" in cls or "linear" in cls.lower():
        key = (cls, leaf)
        c[key] += 1
        samples.setdefault(key, n)

print("== 可注入候选（类名, 叶子名, 数量, 示例路径）==")
for (cls, leaf), cnt in c.most_common(30):
    print(f"{cls:<38} {leaf:<28} x{cnt:<5} e.g. {samples[(cls, leaf)][:70]}")
print("PROBE_OK")
