#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
upload_release.py — 把 Spark-Ops-LoRA 发布包上传到 Hugging Face 与 ModelScope

用法:
  # HF（token 从环境变量或 ~/.cache/huggingface/token 读）
  HF_TOKEN=hf_xxx .venv/bin/python scripts/upload_release.py --platform hf --repo <你的用户名>/spark-ops-lora

  # ModelScope（魔搭）
  MODELSCOPE_TOKEN=xxx .venv/bin/python scripts/upload_release.py --platform ms --repo <你的用户名>/spark-ops-lora

  # 两个平台一起
  HF_TOKEN=... MODELSCOPE_TOKEN=... .venv/bin/python scripts/upload_release.py --platform both --repo <用户名>/spark-ops-lora

包目录默认 /tmp/spark-ops-lora-release，可用 --pkg 指定。
"""
import argparse
import os
import sys

PKG_DEFAULT = "/tmp/spark-ops-lora-release"


def upload_hf(repo_id: str, pkg: str, dry_run: bool = False):
    from huggingface_hub import HfApi, login
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if not token:
        tok_file = os.path.expanduser("~/.cache/huggingface/token")
        if os.path.exists(tok_file):
            token = open(tok_file).read().strip()
    if not token:
        print("❌ 缺少 HF token：请设置 HF_TOKEN 环境变量，或登录 `hf auth login`")
        return False
    if dry_run:
        print(f"[dry-run] 将上传 {pkg} → https://huggingface.co/{repo_id}")
        return True
    try:
        login(token=token, add_to_git_credential=False)
    except TypeError:
        login(token=token)
    api = HfApi()
    api.create_repo(repo_id=repo_id, repo_type="model", exist_ok=True)
    api.upload_folder(
        folder_path=pkg,
        repo_id=repo_id,
        repo_type="model",
        ignore_patterns=["README_HF.md", "*.tmp"],
        commit_message="Add Spark-Ops-LoRA v4: Inkling-2-Mini ops assistant adapter (loss 1.25, acc 72%)",
    )
    print(f"✅ Hugging Face 上传完成: https://huggingface.co/{repo_id}")
    return True


def upload_ms(repo_id: str, pkg: str, dry_run: bool = False):
    from modelscope.hub.api import HubApi
    token = os.environ.get("MODELSCOPE_TOKEN") or os.environ.get("MODELSCOPE_API_TOKEN")
    if not token:
        print("❌ 缺少 ModelScope token：请设置 MODELSCOPE_TOKEN 环境变量")
        return False
    if dry_run:
        print(f"[dry-run] 将上传 {pkg} → https://modelscope.cn/models/{repo_id}")
        return True
    api = HubApi()
    api.login(token)
    api.upload_folder(
        folder_path=pkg,
        repo_id=repo_id,
        repo_type="model",
        commit_message="Add Spark-Ops-LoRA v4: Inkling-2-Mini ops assistant adapter (loss 1.25, acc 72%)",
    )
    print(f"✅ ModelScope 上传完成: https://modelscope.cn/models/{repo_id}")
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", choices=["hf", "ms", "both"], default="both")
    ap.add_argument("--repo", required=True, help="形如 <用户名>/spark-ops-lora")
    ap.add_argument("--pkg", default=PKG_DEFAULT)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not os.path.isdir(args.pkg):
        print(f"❌ 发布包不存在: {args.pkg}")
        sys.exit(1)

    print(f"发布包: {args.pkg}")
    for f in sorted(os.listdir(args.pkg)):
        p = os.path.join(args.pkg, f)
        if os.path.isfile(p):
            print(f"  - {f}  ({os.path.getsize(p)/1e6:.1f} MB)")
        else:
            print(f"  - {f}/")

    ok = True
    if args.platform in ("hf", "both"):
        ok &= upload_hf(args.repo, args.pkg, args.dry_run)
    if args.platform in ("ms", "both"):
        ok &= upload_ms(args.repo, args.pkg, args.dry_run)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
