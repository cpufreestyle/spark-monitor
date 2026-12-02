#!/usr/bin/env bash
# DGX 事件只读取证脚本（经 sudo -S 执行；只读，不修改任何文件、不终止任何进程）
# 用法: 由本机通过 ssh_utils 的连接以 `sudo -S -p '' bash -s < 本文件` 方式投递，密码走 stdin 的首行
echo "== C. 事发公钥出现在哪些文件 =="
k=$(awk 'NR==1{print $2}' /root/.ssh/authorized_keys)
grep -rlF -- "$k" /root/.ssh /home/*/.ssh 2>/dev/null

echo "== C2. 各家目录 .ssh 概况 =="
for d in /root/.ssh /home/*/.ssh; do
  echo "-- $d (owner $(stat -c %U "$d" 2>/dev/null))"
  ls -la --time-style=long-iso "$d" 2>/dev/null | tail -n +2 | awk '{print "   ", $6, $7, $8, $1, $3}'
done

echo "== H. frpc 配置(凭据已隐去) =="
sed -E 's/((token|auth\.[a-zA-Z_]+|password|pwd|secret|metadatas\.accessToken)[[:space:]]*=[[:space:]]*).*/\1<hidden>/I' /home/xsuper/frp/frpc.toml 2>&1 \
  | grep -v '^[[:space:]]*#' | grep -v '^[[:space:]]*$' | cut -c1-140 | head -50

echo "== I. frpc 进程 =="
ps -o pid,user,lstart,etime,cmd -C frpc 2>&1 | cut -c1-150

echo "== J. 监听端口与归属进程 =="
ss -tlnp 2>/dev/null | awk 'NR>1{print $4, $6}' | cut -c1-170

echo "== K. 本机当前对外连接 =="
ss -tnp state established 2>/dev/null | awk 'NR>1{print $3" -> "$4, $6}' | cut -c1-170 | head -12

echo "== L. 事发窗口 root 的每次登录起止 =="
journalctl _COMM=sshd --since '2026-11-26 20:30:00' --until '2026-11-26 20:45:00' --no-pager 2>&1 \
  | grep -E 'Accepted|session opened|session closed|Disconnected from user|Failed password|Invalid user' \
  | cut -c1-150

# 注: 原先的 M 项(全量扫描 sshd 日志按日统计 root 公钥登录)耗时超过读取超时，已移除。
# 需要时单独跑: journalctl _COMM=sshd --since '2026-11-01' | grep 'Accepted publickey for root' | awk '{print $1,$2}' | sort | uniq -c
