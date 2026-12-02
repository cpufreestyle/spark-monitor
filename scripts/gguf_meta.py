#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gguf_meta.py — 读取 GGUF 头部元数据（只读文件头，不加载权重）"""
import os
import struct
import sys

GGUF_TYPES = {
    0: ('B', 1), 1: ('b', 1), 2: ('H', 2), 3: ('h', 2),
    4: ('I', 4), 5: ('i', 4), 6: ('f', 4), 7: ('?', 1),
    10: ('Q', 8), 11: ('q', 8), 12: ('d', 8),
}


def safe_path(raw: str) -> str:
    """规范化并校验路径：禁止 ..、限制在允许根目录内、必须是 .gguf 文件。

    允许根目录（按顺序取第一个存在的）：
      1. 环境变量 GGUF_ALLOWED_ROOTS（冒号分隔的多个根）
      2. 环境变量 SPARK_MODELS_DIR
      3. 当前工作目录
    """
    if not raw:
        raise SystemExit("用法: gguf_meta.py <模型.gguf>")
    # 显式拒绝含 .. 的原始路径（规范化前就拦，避免 realpath 抹平）
    if ".." in raw.replace("\\", "/").split("/"):
        raise SystemExit(f"拒绝：路径含 .. 段: {raw}")

    roots = []
    env_roots = os.environ.get("GGUF_ALLOWED_ROOTS", "")
    if env_roots:
        roots.extend(r for r in env_roots.split(":") if r)
    models_dir = os.environ.get("SPARK_MODELS_DIR", "")
    if models_dir:
        roots.append(models_dir)
    roots.append(os.getcwd())
    roots = [os.path.realpath(r) for r in roots if r]

    resolved = os.path.realpath(raw)
    if not any(resolved == root or resolved.startswith(root + os.sep) for root in roots):
        raise SystemExit(
            f"拒绝：路径越界 {resolved}\n允许根目录: {', '.join(roots)}\n"
            f"如需读取其他位置，请设置 GGUF_ALLOWED_ROOTS=<目录>")
    if not resolved.lower().endswith(".gguf"):
        raise SystemExit(f"拒绝：只接受 .gguf 文件: {resolved}")
    if not os.path.isfile(resolved):
        raise SystemExit(f"文件不存在: {resolved}")
    return resolved


def read_str(f):
    n = struct.unpack('<Q', f.read(8))[0]
    return f.read(n).decode('utf-8', 'replace')


def read_val(f, t):
    if t == 8:
        return read_str(f)
    if t == 9:  # array
        et = struct.unpack('<I', f.read(4))[0]
        n = struct.unpack('<Q', f.read(8))[0]
        if et in GGUF_TYPES:
            fmt, sz = GGUF_TYPES[et]
            f.read(n * sz)
            return f'<array[{n}] of type {et}>'
        for _ in range(n):
            read_val(f, et)
        return f'<array[{n}]>'
    fmt, sz = GGUF_TYPES[t]
    return struct.unpack('<' + fmt, f.read(sz))[0]


def main(path):
    path = safe_path(path)
    with open(path, 'rb') as f:
        magic = f.read(4)
        if magic != b'GGUF':
            print('不是 GGUF 文件')
            return 1
        ver = struct.unpack('<I', f.read(4))[0]
        n_tensors = struct.unpack('<Q', f.read(8))[0]
        n_kv = struct.unpack('<Q', f.read(8))[0]
        print(f'GGUF v{ver} | 张量 {n_tensors} | 元数据 {n_kv} 项')
        print('--- 关键元数据 ---')
        keys_of_interest = ('context_length', 'block_count', 'head_count',
                            'embedding_length', 'expert', 'rope', 'quantization')
        for _ in range(n_kv):
            k = read_str(f)
            t = struct.unpack('<I', f.read(4))[0]
            v = read_val(f, t)
            if any(s in k.lower() for s in keys_of_interest):
                print(f'  {k} = {v}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ''))
