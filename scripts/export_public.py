#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把当前仓库导出一份可公开的脱敏快照。

用途：公开镜像（gitee.com/cpufreestyle/spark-monitor-public）不该带内部交接文档，
也不该带真实主机名 / 用户名 / 密码 / 本地绝对路径。本脚本从 git HEAD 打包，
做替换后写到目标目录，并做一次残留自检。

用法:
    python3 scripts/export_public.py /tmp/spark-monitor-public

退出码 1 表示仍有敏感值残留，此时不要推送。
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
EXCLUDE = {"HANDOFF.md", "refactoring-handoff_2026-09-24.md"}
BINARY = {".png", ".icns", ".mp4", ".jpg", ".jpeg", ".zip", ".gz"}

ENV_TEMPLATE = """# Spark 监控面板环境变量配置模板
# 复制此文件为 .env 并填入实际值（.env 已被 .gitignore 排除，禁止提交）

# SSH 连接配置
SPARK_SSH_HOST=your.server.ip
SPARK_SSH_PORT=22
SPARK_SSH_USER=your_user
SPARK_SSH_PASS=your_password

# 监控服务配置
SPARK_HTTP_PORT=8888
# 引擎切换面板端口（engine_switcher.py）
# SPARK_ENGINE_HTTP_PORT=8889

# 服务器路径
SPARK_MODELS_DIR=/home/user/models

# 健康告警 Webhook（可选，支持企业微信/钉钉/Slack 等）
# SPARK_ALERT_WEBHOOK=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=YOUR_KEY
"""


def env_secrets():
    """从 .env / config 里收集需要脱敏的真实值"""
    vals = set()
    env = REPO / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            v = v.strip().strip('"').strip("'")
            if len(v) >= 3 and re.search(r"HOST|USER|PASS|IP|TOKEN|KEY|SECRET", k, re.I):
                vals.add(v)
    return vals


def export(dest: pathlib.Path):
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    tar = subprocess.run(["git", "-C", str(REPO), "archive", "HEAD"], capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(dest)], input=tar.stdout, check=True)

    for name in EXCLUDE:
        p = dest / name
        if p.exists():
            p.unlink()
            print("excluded:", name)

    secrets = env_secrets()
    home = str(pathlib.Path.home())

    for p in dest.rglob("*"):
        if not p.is_file() or ".git" in p.parts or p.suffix.lower() in BINARY:
            continue
        try:
            s = p.read_text(encoding="utf-8")
        except Exception:
            continue
        o = s
        for v in sorted(secrets, key=len, reverse=True):
            repl = "your-server.example.com" if ("." in v and len(v) > 8) else "your_user"
            s = s.replace(v, repl)
        s = s.replace(home, "~")
        s = re.sub(r"SPARK_SSH_HOST=[^\n`]*", "SPARK_SSH_HOST=your.server.ip", s)
        s = re.sub(r"SPARK_SSH_USER=[^\n`]*", "SPARK_SSH_USER=your_user", s)
        s = re.sub(r"SPARK_SSH_PASS=[^\n`]*", "SPARK_SSH_PASS=your_password", s)
        if s != o:
            p.write_text(s, encoding="utf-8")

    (dest / ".env.example").write_text(ENV_TEMPLATE, encoding="utf-8")
    print("written:", dest)


def check(dest: pathlib.Path) -> int:
    secrets = env_secrets()
    bad = []
    for p in dest.rglob("*"):
        if not p.is_file() or ".git" in p.parts or p.suffix.lower() in BINARY:
            continue
        try:
            s = p.read_text(encoding="utf-8")
        except Exception:
            continue
        if any(v in s for v in secrets):
            bad.append(str(p.relative_to(dest)))
        if str(pathlib.Path.home()) in s and "docs/screenshots" not in str(p):
            bad.append(str(p.relative_to(dest)) + " (home path)")
    if bad:
        print("残留敏感内容:", sorted(set(bad)))
        return 1
    print("自检通过：无 .env 真实值与本地绝对路径残留")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    target = pathlib.Path(sys.argv[1]).resolve()
    export(target)
    sys.exit(check(target))
