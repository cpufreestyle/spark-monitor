#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ckpt_keys.py — 打印 Inkling-2-Mini checkpoint 的键名（固定路径，只读诊断）"""
import json

INDEX = "/home/Developer/spark/models/Inkling-2-Mini/model.safetensors.index.json"


def main():
    with open(INDEX, encoding="utf-8") as f:
        d = json.load(f)
    keys = list(d["weight_map"].keys())
    print(f"总键数 {len(keys)}")
    layer0 = [k for k in keys if ".layers.0." in k]
    print(f"layers.0 下 {len(layer0)} 个:")
    for k in layer0:
        print("  " + k)


if __name__ == "__main__":
    main()
