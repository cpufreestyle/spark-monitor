#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gen_public_dataset.py — 从训练数据生成可公开版本（脱敏）

脱敏原则:
  - 账号名/主机标识 → 泛化占位符（<ACCOUNT>、<SERVER>）
  - 真实矿池名/币种 → 泛化（"某挖矿程序 stratum 协议"）
  - 具体端口 → 保留（技术教学价值，且非安全敏感）
  - 安全建议类文本（sudo -S 等）→ 保留（这是价值所在，无凭据值）
用法: python3 gen_public_dataset.py [src.jsonl]  （默认 v4 种子集；v5 传 ops_train_v5 路径）
输出: scripts/data/ops_train_public.jsonl
"""
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else SCRIPT_DIR / "data" / "ops_train_seed.jsonl"
OUT = SCRIPT_DIR / "data" / "ops_train_public.jsonl"

RULES = [
    (r'Developer', '<ACCOUNT>'),
    (r'amd395', '<SECOND_HOST>'),
    (r'nvdspk01', '<LEGACY_ACCOUNT>'),
    (r'xsuper', '<ACCOUNT_B>'),
    # 本会话新增：v5 数据里的本机路径/会话标识
    (r'/home/Developer', '/home/<ACCOUNT>'),
    # 矿池/币种名泛化（保留技术特征 stratum，去掉真实币种名）——先处理长短语，避免替换后语病
    (r'sparkminer——\u201c?Pearl \(PRL\) stratum miner\u201d?挖矿程序', '某 stratum 协议 GPU 挖矿程序'),
    (r"sparkminer——'Pearl \(PRL\) stratum miner'挖矿程序", '某 stratum 协议 GPU 挖矿程序'),
    (r'——.{0,4}Pearl \(PRL\) stratum miner.{0,6}挖矿程序', '——某 stratum 协议 GPU 挖矿程序'),
    (r'sparkminer', '某挖矿程序'),
    (r'Pearl \(PRL\) stratum miner', '某 stratum 协议 GPU 挖矿程序'),
    (r'Pearl 币', '某加密货币'),
    (r'挖 Pearl 币', '进行加密货币挖矿'),
    # 具体主机/域名泛化（保险起见，虽然审计为 0）
    (r'public-ip-[a-z]+:\d+', '<SERVER_HOST>:<PORT>'),
    (r'public-ip-[a-z]+', '<SERVER_HOST>'),
]


def sanitize(text: str) -> str:
    for pat, repl in RULES:
        text = re.sub(pat, repl, text)
    # 语病修复：替换后可能出现的叠词/重复
    fixes = [
        (r'某挖矿程序——某 stratum 协议 GPU 挖矿程序', '某 stratum 协议 GPU 挖矿程序'),
        (r'挖矿程序挖矿程序', '挖矿程序'),
        (r'某挖矿程序挖矿程序', '某挖矿程序'),
        (r'挖矿程序 挖矿程序', '挖矿程序'),
        (r"某挖矿程序——'某 stratum 协议 GPU 挖矿程序'挖矿程序", '某 stratum 协议 GPU 挖矿程序'),
    ]
    for pat, repl in fixes:
        text = re.sub(pat, repl, text)
    return text


def main():
    rows = [json.loads(l) for l in SRC.open(encoding="utf-8")]
    n, remaining = 0, []
    for r in rows:
        for m in r["messages"]:
            m["content"] = sanitize(m["content"])
        remaining.append(r)
        n += 1
    OUT.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in remaining) + "\n",
        encoding="utf-8")

    # 复扫验证
    text = OUT.read_text(encoding="utf-8")
    checks = {
        "账号名残留": len(re.findall(r'Developer|nvdspk01|amd395|xsuper', text)),
        "矿池名残留": len(re.findall(r'Pearl|PRL|sparkminer', text)),
        "主机名残留": len(re.findall(r'public-ip-', text)),
    }
    print(f"已生成 {n} 条 → {OUT}")
    for k, v in checks.items():
        print(f"  {k}: {v} {'✅' if v == 0 else '❌ 需人工复核'}")


if __name__ == "__main__":
    main()
