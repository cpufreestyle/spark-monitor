#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""inspect_lora.py — 打印 LoRA 适配器的键名结构，用于诊断与 vLLM 的命名兼容性"""
import re
import sys

from safetensors.torch import load_file


def main(path: str):
    sd = load_file(path)
    keys = sorted(sd.keys())
    print(f"总键数: {len(keys)}")
    print(f"张量样例: {keys[0]}  shape={tuple(sd[keys[0]].shape)}")

    mods = sorted({re.sub(r"\.lora_[AB](\.[a-z_]+)?$", "", k) for k in keys})
    print(f"模块数: {len(mods)}")
    for m in mods[:8]:
        print(f"  {m}")

    # 提取“叶子模块名”集合（用于和 vLLM 期望名对比）
    leaf = sorted({m.split(".")[-2] if m.split(".")[-1] == "linear" else m.split(".")[-1]
                   for m in mods})
    print(f"叶子模块名: {leaf}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
