#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
export_dgx_evidence.py — 将 DGX 挖矿事件的关键证据导出到本机（只读取证）

原则:
  - 服务器侧零写入: 所有数据仅经 SSH 通道读出, 只写入本机证据目录
  - sudo 密码走 stdin 首行, 不出现在远端命令行/进程列表
  - memfd 内存区是易失证据(进程结束即消失), 优先导出
内容:
  - 进程快照: ps / maps / status / cmdline / cgroup / fd
  - memfd: 主程序段 + /memfd:gemm 内核段头部
  - 日志: 事发窗口(11-26 20:00-22:40) sshd 全文、11-27/11-29 root 登录行、
          auth.log* 按文件统计 Failed password(补此前两次超时的 H2)
  - 现场快照: nvidia-smi pmon / ss -tanp / /root/.bash_history / .wget-hsts
输出: ~/dgx-incident-20261129/  (含 00_MANIFEST.md 与 sha256)
用法: .venv/bin/python scripts/export_dgx_evidence.py
说明: 远程命令均为本脚本内置的静态字符串(仅 PID 常量占位), 不接受任何外部输入;
      本地写文件路径由 pathlib 常量拼接, 文件名均为脚本内固定字面量。
"""
import hashlib
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ssh_utils import get_ssh_client, SSH_PASS  # 凭据从 .env 读取

PID = "3750342"
OUT = (Path.home() / "dgx-incident-20261129").resolve()
saved = []

client = get_ssh_client()
os.makedirs(OUT, exist_ok=True)


def sudo_text(script, timeout=90):
    """经 sudo 执行一段只读 bash(-s)。script 为脚本内置静态字符串，不含外部输入。"""
    stdin, stdout, stderr = client.exec_command("sudo -S -p '' bash -s", timeout=timeout)
    stdin.write(SSH_PASS + "\n")
    stdin.write(script)
    stdin.flush()
    stdin.channel.shutdown_write()
    out = stdout.read().decode("utf-8", errors="replace").strip()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    return out, err


def sudo_read_mem(skip, count, timeout=240):
    """经 sudo 读取 /proc/PID/mem 的 [skip, skip+count) 区间，返回 bytes。
    dd 的 iflag 由远端 GNU dd 支持；参数均来自本脚本对 maps 常量区间的计算。"""
    cmd = ("sudo -S -p '' dd if=/proc/%s/mem bs=1M iflag=skip_bytes,count_bytes "
           "skip=%d count=%d status=none" % (PID, skip, count))
    stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    stdin.write(SSH_PASS + "\n")
    stdin.flush()
    stdin.channel.shutdown_write()
    data = stdout.read()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    return data, err


def save_text(name, text, note):
    p = OUT / name          # name 为脚本内固定字面量（"01_…"/"00_…"），无用户输入
    with p.open("w", encoding="utf-8") as f:
        f.write(text.rstrip() + "\n")
    saved.append((name, p.stat().st_size, note))
    print("  saved %s (%d B)" % (name, p.stat().st_size))


def save_bin(name, data, note):
    p = OUT / name          # name 为脚本内固定字面量（"05_memfd_…bin"），无用户输入
    with p.open("wb") as f:
        f.write(data)
    saved.append((name, p.stat().st_size, note))
    print("  saved %s (%d B)" % (name, p.stat().st_size))


def main():
    # 0) 进程仍在?
    alive_out, _ = sudo_text("ps -o pid=,etime= -p %s --no-headers 2>&1" % PID, timeout=20)
    print("进程状态:", alive_out or "(已退出)")
    alive = PID in alive_out

    # 1) 进程元数据
    print("[1/5] 进程元数据…")
    meta, _ = sudo_text(
        "ps -o pid,user,lstart,etime,stat,pcpu,pmem,nlwp -p %s; "
        "echo '--- maps(memfd 行):'; grep memfd /proc/%s/maps; "
        "echo '--- cmdline:'; tr '\\0' ' ' </proc/%s/cmdline; echo; "
        "echo '--- status 前12行:'; head -12 /proc/%s/status; "
        "echo '--- cgroup:'; cat /proc/%s/cgroup; "
        "echo '--- fd:'; ls -l /proc/%s/fd 2>&1 | tail -n +2 | awk '{print $9, $10, $11}'"
        % ((PID,) * 6),
        timeout=60)
    save_text("01_process_meta.txt", meta, "进程元数据与 memfd 映射")

    # 2) 现场快照
    print("[2/5] 现场快照…")
    snap, _ = sudo_text(
        "nvidia-smi pmon -c 1 2>&1 | head -12; "
        "echo '--- 连接:'; ss -tanp 2>/dev/null | grep -E 'pid=%s|:7000|:8048' | cut -c1-170; "
        "echo '--- /root/.bash_history:'; cat /root/.bash_history 2>&1; "
        "echo '--- /root/.wget-hsts:'; cat /root/.wget-hsts 2>&1" % PID,
        timeout=60)
    save_text("02_snapshot.txt", snap, "GPU/连接快照与 root 历史记录")

    # 3) 日志
    print("[3/5] 日志证据…")
    jour, _ = sudo_text(
        "echo '=== 事发窗口 2026-11-26 20:00-22:40 sshd 全文 ==='; "
        "journalctl _COMM=sshd --since '2026-11-26 20:00:00' --until '2026-11-26 22:40:00' --no-pager -o short-iso 2>&1; "
        "echo '=== 2026-11-27 root 登录行 ==='; "
        "journalctl _COMM=sshd --since '2026-11-27' --until '2026-11-28' --no-pager 2>/dev/null | grep -E 'Accepted|Failed|Invalid' | head -30; "
        "echo '=== 2026-11-29 root 登录行 ==='; "
        "journalctl _COMM=sshd --since '2026-11-29' --no-pager 2>/dev/null | grep -E 'Accepted publickey for root' | head -10",
        timeout=120)
    save_text("03_sshd_journal_window.txt", jour, "事发窗口 sshd 日志全文与后续 root 登录")

    # auth.log 按文件统计（补 H2：暴力破解的时间跨度）
    auth, _ = sudo_text(
        "for f in /var/log/auth.log /var/log/auth.log.1 /var/log/auth.log.2.gz /var/log/auth.log.3.gz /var/log/auth.log.4.gz; do "
        "  [ -f \"$f\" ] || continue; "
        "  case \"$f\" in *.gz) n=$(zgrep -c 'Failed password' \"$f\" 2>/dev/null);; "
        "  *) n=$(grep -c 'Failed password' \"$f\" 2>/dev/null);; esac; "
        "  case \"$f\" in *.gz) d=$(zgrep -m1 -oE '^[A-Z][a-z]{2} +[0-9]+' \"$f\" 2>/dev/null);; "
        "  *) d=$(grep -m1 -oE '^[A-Z][a-z]{2} +[0-9]+' \"$f\" 2>/dev/null);; esac; "
        "  echo \"$f: failed=$n first_entry=$d\"; "
        "done",
        timeout=90)
    save_text("04_authlog_failed_stats.txt", auth, "auth.log* 按文件统计 Failed password（暴力破解时间跨度）")

    # 4) memfd 易失证据（仅在进程存活时）
    if alive:
        print("[4/5] memfd 内存证据（易失，优先）…")
        maps, _ = sudo_text("cat /proc/%s/maps" % PID, timeout=30)
        ranges = {}  # name -> (start, capped_length)
        for line in maps.splitlines():
            parts = line.split()
            if len(parts) >= 6 and parts[1].startswith("r") and parts[5].startswith("/memfd"):
                name = "/memfd:gemm" if parts[5] == "/memfd:gemm" else "/memfd:"
                if name in ranges:
                    continue
                s, e = parts[0].split("-")
                start, end = int(s, 16), int(e, 16)
                limit = 2 * 1024 * 1024 if name.endswith("gemm") else 32 * 1024 * 1024
                ranges[name] = (start, min(end - start, limit))
        for name, (start, length) in ranges.items():
            label = "gemm_head" if name.endswith("gemm") else "main_full"
            print("  reading %s (%s): %d bytes …" % (name, label, length))
            data, err = sudo_read_mem(start, length)
            if data:
                fname = ("05_memfd_gemm_%s.bin" if name.endswith("gemm") else "05_memfd_main_%s.bin") % label
                save_bin(fname, data, "memfd %s 段 (%s)" % (name, label))
            else:
                print("  %s 读取失败: %s" % (name, err[:160]))
    else:
        print("[4/5] 进程已退出，跳过 memfd")

    # 5) 清单
    print("[5/5] 生成清单…")
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    lines = [
        "# DGX 挖矿事件证据包",
        "",
        "- 导出时间: %s（UTC）" % now,
        "- 导出方式: 只读。服务器侧零写入（无临时文件、无配置改动），数据经 SSH 读出后仅存本机",
        "- 事件概述: PID %s 伪装为 python3，实为 sparkminer（Pearl/PRL stratum miner），" % PID,
        "  2026-11-26 20:40:22 UTC 由持 root 公钥者经 frp 隧道(6080)登录后从 /tmp 启动并删除本体；",
        "  程序经 memfd 内存加载；矿池 148.66.48.30:8048；无持久化机制。",
        "",
        "| 文件 | 大小 | sha256(前16) | 说明 |",
        "|---|---|---|---|",
    ]
    for name, size, note in saved:
        h = hashlib.sha256((OUT / name).read_bytes()).hexdigest()
        lines.append("| %s | %d | `%s` | %s |" % (name, size, h[:16] + "…", note))
    save_text("00_MANIFEST.md", "\n".join(lines), "本目录清单与校验值")

    print("\n完成。证据目录: %s" % OUT)
    print("共 %d 个文件，总计 %.1f MB" % (len(saved), sum(s for _, s, _ in saved) / 1048576.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
