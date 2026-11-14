#!/usr/bin/env bash
# DGX Spark 本机自检（只读）—— 在 DGX 上执行，用于确认 sshd / 端口 / 授权文件状态
#
# 用法:  bash scripts/dgx_selfcheck.sh
# 约束:  全部为只读查询，不修改任何配置、不重启任何服务
# 场景:  公网 SSH 拿不到 banner 时，判断是 sshd 停了、端口映射没了、还是账号被收回

set -u
say() { printf '\n=== %s ===\n' "$1"; }

SSH_USER="${SSH_USER:-nvdspk01}"

say "主机与身份"
hostname; whoami; date -Is 2>/dev/null || date
uname -sr

say "sshd 进程与服务"
pgrep -a sshd || echo "sshd 未运行"
(systemctl status ssh --no-pager -l 2>/dev/null \
 || systemctl status sshd --no-pager -l 2>/dev/null \
 || service ssh status 2>/dev/null) | head -15

say "监听端口 (22/1919/4000/8001)"
(ss -tlnp 2>/dev/null || netstat -tlnp 2>/dev/null) \
 | grep -E ':(22|1919|4000|8001)[[:space:]]' \
 || echo "以上端口均未监听"

say "sshd 生效配置（关键项）"
sshd -T 2>/dev/null \
 | grep -E '^(port|listenaddress|permitrootlogin|passwordauthentication|pubkeyauthentication|allowusers|denyusers|maxstartups)' \
 || echo "sshd -T 不可用（可能需要 root）"

say "防火墙"
(ufw status verbose 2>/dev/null | head -10) || true
(iptables -S 2>/dev/null | head -20) || true
(nft list ruleset 2>/dev/null | head -20) || true
if ! command -v ufw >/dev/null && ! command -v iptables >/dev/null && ! command -v nft >/dev/null; then
  echo "无 ufw / iptables / nft"
fi

say "账户与授权文件 ($SSH_USER)"
getent passwd "$SSH_USER" || echo "用户 $SSH_USER 不存在"
passwd -S "$SSH_USER" 2>/dev/null || echo "passwd -S 需要 root"
ls -ld "/home/$SSH_USER/.ssh" 2>/dev/null
ls -l "/home/$SSH_USER/.ssh/authorized_keys" 2>/dev/null
wc -l "/home/$SSH_USER/.ssh/authorized_keys" 2>/dev/null
echo "--- .ssh 目录应为 700、authorized_keys 应为 600 ---"

say "最近登录记录"
last -n 8 2>/dev/null

say "sshd 日志（最近 25 行）"
(journalctl -u ssh -n 25 --no-pager 2>/dev/null \
 || journalctl -u sshd -n 25 --no-pager 2>/dev/null) | tail -25

say "推理服务现状"
docker ps --format '{{.Names}}\t{{.Status}}\t{{.Ports}}' 2>/dev/null || echo "docker 不可用或无容器"
curl -s -m 3 -o /dev/null -w 'litellm :4000 -> %{http_code}\n' http://127.0.0.1:4000/health 2>/dev/null || true
curl -s -m 3 -o /dev/null -w 'vllm    :8001 -> %{http_code}\n' http://127.0.0.1:8001/v1/models 2>/dev/null || true

say "完成"
