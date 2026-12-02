#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lora_map_probe.py — 对比 LoRA 适配器与 checkpoint 的模块形状，推断命名映射

只读诊断，固定路径。
"""
import json
import re

from safetensors import safe_open
from safetensors.torch import load_file

CKPT_DIR = "/home/Developer/spark/models/Inkling-2-Mini"
INDEX = f"{CKPT_DIR}/model.safetensors.index.json"
ADAPTER = "/home/Developer/spark/train/lora_ops_v4/adapter_model.safetensors"


def main():
    # 1) 适配器：每种叶子模块的 lora_A 形状（r, in_features）
    sd = load_file(ADAPTER)
    leaf_shapes = {}
    for k, v in sd.items():
        if "lora_A" not in k:
            continue
        m = re.match(r".*layers\.(\d+)\.(.+)\.lora_A\.weight$", k)
        if not m:
            continue
        leaf = m.group(2)
        leaf_shapes.setdefault(leaf, set()).add(tuple(v.shape))
    print("=== 适配器叶子模块 → lora_A 形状 ===")
    for leaf, shapes in sorted(leaf_shapes.items()):
        print(f"  {leaf:60s} {sorted(shapes)}")

    # 2) checkpoint：layer0 的 attn 权重形状
    with open(INDEX, encoding="utf-8") as f:
        idx = json.load(f)
    wm = idx["weight_map"]
    print("\n=== checkpoint layer0 的 attn 张量形状 ===")
    targets = [k for k in wm if ".layers.0.attn." in k and k.endswith(".weight")]
    by_file = {}
    for k in targets:
        by_file.setdefault(wm[k], []).append(k)
    for fname, keys in by_file.items():
        with safe_open(f"{CKPT_DIR}/{fname}", framework="pt") as f:
            for k in sorted(keys):
                try:
                    shape = tuple(f.get_slice(k).get_shape())
                except Exception as e:
                    shape = f"err {e}"
                print(f"  {k.replace('model.llm.layers.0.attn.', ''):32s} {shape}")


if __name__ == "__main__":
    main()
