"""
共享 SSH 连接管理模块
- 凭据统一从 .env / 环境变量读取（SPARK_SSH_*，禁止硬编码）
- 提供带重试、指数退避、熔断器的连接管理 get_ssh_client / ssh_exec
- 供 monitor.py / engine_switcher.py / install 脚本复用
"""

import json
import logging
import os
import threading
import time

import paramiko

# paramiko 内部 transport 线程在连接失败时会经 logging 向 stderr 刷完整
# traceback（服务器宕机时可累积数十万行），这里静默之；诊断信息由本模块
# 的 [SSH] print 提供
logging.getLogger("paramiko").setLevel(logging.CRITICAL)
logging.getLogger("paramiko").addHandler(logging.NullHandler())

# ============ .env 加载 ============
def _load_dotenv():
    """从项目根目录 .env 文件加载环境变量（不覆盖已有）"""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, _, val = line.partition("=")
                key, val = key.strip(), val.strip()
                if key and key not in os.environ:
                    os.environ[key] = val

_load_dotenv()

# ============ 配置 ============
SSH_HOST = os.environ.get("SPARK_SSH_HOST", "")
SSH_PORT = int(os.environ.get("SPARK_SSH_PORT", "22"))
SSH_USER = os.environ.get("SPARK_SSH_USER", "")
SSH_PASS = os.environ.get("SPARK_SSH_PASS", "")

# 连接对象与互斥锁
ssh_client = None
ssh_lock = threading.Lock()

# SSH 连接状态跟踪
ssh_state = {
    "status": "disconnected",     # connected / reconnecting / disconnected / circuit_open
    "consecutive_failures": 0,
    "last_success": 0,
    "last_failure": 0,
    "last_error": "",
    "circuit_open_until": 0,       # 熔断器打开截止时间
    "last_error_kind": "",         # 最近一次失败的错误分类（classify_ssh_error 的返回值）
    "last_error_hint": "",         # 面板展示用中文提示（只取本地常量表，不回显原始异常）
    "cooldown_seconds": 0,         # 当前熔断冷却时长，0 表示未熔断
}
SSH_MAX_RETRIES = 3               # 单次调用最大重试次数
SSH_BACKOFF_BASE = 2              # 指数退避基数(秒)
SSH_CIRCUIT_THRESHOLD = 10        # 连续失败N次后触发熔断
SSH_CIRCUIT_COOLDOWN = 60         # 熔断冷却时间(秒)
SSH_CIRCUIT_COOLDOWN_MAX = 1800   # 熔断冷却上限(秒)

# SSH 失败分类 → 面板中文提示。面板只展示这里的常量文案，不回显原始异常文本
SSH_ERROR_HINTS = {
    "banner_missing": "远端 SSH 无响应（端口映射或授权已变更）",
    "auth_failed": "认证被拒（访问权限可能已收回）",
    "timeout": "连接超时（网络或代理不通）",
    "refused": "连接被拒绝（端口未监听）",
    "network": "网络不可达（DNS/路由异常）",
    "unknown": "未知错误",
}


def classify_ssh_error(msg):
    """把 SSH 异常文本归类为 SSH_ERROR_HINTS 的键，供面板展示"""
    text = str(msg or "").lower()
    if ("authentication failed" in text or "permission denied" in text
            or "bad authentication type" in text):
        return "auth_failed"
    if ("error reading ssh protocol banner" in text or "banner exchange" in text
            or "connection closed by remote host" in text
            or "no existing session" in text):
        return "banner_missing"
    if "connection refused" in text:
        return "refused"
    if "timed out" in text or "timeouterror" in text or "timeout" in text:
        return "timeout"
    if ("getaddrinfo" in text or "no route to host" in text
            or "network is unreachable" in text
            or "name or service not known" in text):
        return "network"
    return "unknown"


def failure_cooldown(failures):
    """熔断冷却时长：连续失败每满 10 次翻倍，封顶 SSH_CIRCUIT_COOLDOWN_MAX"""
    if failures < SSH_CIRCUIT_THRESHOLD:
        return SSH_CIRCUIT_COOLDOWN
    step = failures // SSH_CIRCUIT_THRESHOLD
    if step > 10:
        return SSH_CIRCUIT_COOLDOWN_MAX
    return min(SSH_CIRCUIT_COOLDOWN_MAX, SSH_CIRCUIT_COOLDOWN * (2 ** (step - 1)))

# 告警回调（由 monitor.py 注入 send_alert，避免循环依赖）
_alert_hook = None


def set_alert_hook(fn):
    """注册告警回调，熔断等严重事件发生时调用"""
    global _alert_hook
    _alert_hook = fn


# ============ SSH 连接管理 ============
def _reset_ssh(reason: str = ""):
    """安全关闭并重置 SSH 连接"""
    global ssh_client
    with ssh_lock:
        if ssh_client:
            try:
                ssh_client.close()
            except Exception:
                pass
            ssh_client = None
    if reason:
        print(f"[SSH] 连接重置: {reason}", flush=True)


def get_ssh_client():
    global ssh_client
    now = time.time()

    # 熔断器检查：连续失败过多时暂停连接尝试
    if ssh_state["consecutive_failures"] >= SSH_CIRCUIT_THRESHOLD:
        if now < ssh_state["circuit_open_until"]:
            raise ConnectionError(
                f"SSH 熔断中（连续{ssh_state['consecutive_failures']}次失败），"
                f"等待 {int(ssh_state['circuit_open_until'] - now)}s 后重试"
            )
        else:
            # 熔断冷却结束，允许半开尝试；计数从零重新累计，避免无限增长
            ssh_state["consecutive_failures"] = 0
            ssh_state["status"] = "reconnecting"

    with ssh_lock:
        if ssh_client is not None:
            try:
                transport = ssh_client.get_transport()
                if transport is not None and transport.is_active():
                    return ssh_client
                ssh_client.close()
                ssh_client = None
            except Exception:
                try:
                    ssh_client.close()
                except Exception:
                    pass
                ssh_client = None

        # 重试连接（指数退避）
        last_err = None
        # 密钥认证优先（SPARK_SSH_KEY_PATH），否则密码认证
        key_path = os.environ.get("SPARK_SSH_KEY_PATH", "")
        auth_kwargs = dict(
            timeout=15,
            banner_timeout=30,
            auth_timeout=30,
            allow_agent=False,
        )
        if key_path and os.path.exists(key_path):
            auth_kwargs.update(key_filename=key_path, look_for_keys=False)
        else:
            auth_kwargs.update(password=SSH_PASS, look_for_keys=False)
        for attempt in range(SSH_MAX_RETRIES):
            try:
                client = paramiko.SSHClient()
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                client.connect(
                    hostname=SSH_HOST,
                    port=SSH_PORT,
                    username=SSH_USER,
                    **auth_kwargs,
                )
                # 设置 TCP keepalive 防止空闲断连
                transport = client.get_transport()
                if transport:
                    transport.set_keepalive(30)  # 每30秒发送keepalive包
                ssh_client = client
                # 更新状态
                ssh_state["status"] = "connected"
                ssh_state["consecutive_failures"] = 0
                ssh_state["last_success"] = time.time()
                ssh_state["last_error"] = ""
                ssh_state["last_error_kind"] = ""
                ssh_state["last_error_hint"] = ""
                ssh_state["cooldown_seconds"] = 0
                print(f"[SSH] 连接成功 {SSH_HOST}:{SSH_PORT}", flush=True)
                return client
            except Exception as e:
                last_err = e
                if attempt < SSH_MAX_RETRIES - 1:
                    wait = SSH_BACKOFF_BASE ** (attempt + 1)
                    print(f"[SSH] 连接失败(尝试 {attempt+1}/{SSH_MAX_RETRIES})，{wait}s后重试: {e}", flush=True)
                    time.sleep(wait)

        # 所有重试均失败
        ssh_state["consecutive_failures"] += 1
        ssh_state["last_failure"] = time.time()
        ssh_state["last_error"] = str(last_err)[:200]
        ssh_state["status"] = "disconnected"
        # 错误分类：只记录分类键 + 中文提示，面板不回显原始异常
        ssh_state["last_error_kind"] = classify_ssh_error(last_err)
        ssh_state["last_error_hint"] = SSH_ERROR_HINTS[ssh_state["last_error_kind"]]

        # 触发熔断器（冷却时长随连续失败次数指数增长）
        if ssh_state["consecutive_failures"] >= SSH_CIRCUIT_THRESHOLD:
            cooldown = failure_cooldown(ssh_state["consecutive_failures"])
            ssh_state["status"] = "circuit_open"
            ssh_state["cooldown_seconds"] = cooldown
            ssh_state["circuit_open_until"] = time.time() + cooldown
            print(f"[SSH] ⚠️ 熔断器打开！连续{ssh_state['consecutive_failures']}次失败（{ssh_state['last_error_hint']}），暂停{cooldown}s", flush=True)
            if _alert_hook:
                _alert_hook(f"SSH 连接失败 {ssh_state['consecutive_failures']} 次（{ssh_state['last_error_hint']}），熔断 {cooldown}s。最后错误: {last_err}")

        raise ConnectionError(f"SSH 连接失败({SSH_MAX_RETRIES}次重试): {last_err}")


def ssh_exec(cmd, timeout=10):
    """Execute a command via SSH and return stdout string."""
    client = get_ssh_client()
    try:
        stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
        result = stdout.read().decode("utf-8", errors="replace")
        # 执行成功，更新状态
        ssh_state["last_success"] = time.time()
        return result
    except Exception as e:
        # 命令执行失败（可能连接已断），重置连接
        err_str = str(e).lower()
        if any(k in err_str for k in ("broken pipe", "connection reset", "eof", "timeout", "channel")):
            _reset_ssh(f"命令执行失败: {e}")
        raise


# ============ 多主机支持 ============
# 主机定义在 config/hosts.json；主主机（primary）继续使用上方 SPARK_SSH_* 凭据，
# 其余主机从 .env 的 <credential_env>_HOST/_PORT/_USER/_PASS 读取凭据。
HOSTS_CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "hosts.json")


def load_hosts_config() -> list:
    """读取主机配置列表（含未启用的），无配置文件时返回空列表"""
    if not os.path.exists(HOSTS_CONFIG_PATH):
        return []
    try:
        with open(HOSTS_CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f).get("hosts", [])
    except (json.JSONDecodeError, IOError) as e:
        print(f"[HOSTS] hosts.json 解析失败: {e}", flush=True)
        return []


def _resolve_host_credentials(cfg: dict) -> dict:
    """按 credential_env 前缀解析一台非主主机的 SSH 凭据"""
    prefix = cfg.get("credential_env", "")
    port = os.environ.get(f"{prefix}_PORT", "22")
    return {
        "host": os.environ.get(f"{prefix}_HOST", ""),
        "port": int(port) if str(port).isdigit() else 22,
        "user": os.environ.get(f"{prefix}_USER", ""),
        "pass": os.environ.get(f"{prefix}_PASS", ""),
    }


# 每台非主主机的连接状态（懒加载连接）
_extra_hosts = {}  # id -> {"cfg": dict, "client": SSHClient|None, "lock": Lock}
_extra_hosts_lock = threading.Lock()


def _get_extra_host_entry(host_id: str):
    cfg = next((h for h in load_hosts_config() if h.get("id") == host_id), None)
    if not cfg:
        raise KeyError(f"未知主机: {host_id}")
    with _extra_hosts_lock:
        entry = _extra_hosts.get(host_id)
        if entry is None:
            entry = {"cfg": cfg, "client": None, "lock": threading.Lock()}
            _extra_hosts[host_id] = entry
    return entry


def get_host_client(host_id: str):
    """获取非主主机的 SSH 连接（带重试；复用已有活跃连接）"""
    entry = _get_extra_host_entry(host_id)
    with entry["lock"]:
        if entry["client"] is not None:
            try:
                transport = entry["client"].get_transport()
                if transport is not None and transport.is_active():
                    return entry["client"]
            except Exception:
                pass
            try:
                entry["client"].close()
            except Exception:
                pass
            entry["client"] = None

        cred = _resolve_host_credentials(entry["cfg"])
        if not cred["host"] or not cred["user"]:
            raise ConnectionError(f"主机 {host_id} 凭据未配置（.env 缺少 {entry['cfg'].get('credential_env','')}_*）")

        last_err = None
        for attempt in range(SSH_MAX_RETRIES):
            try:
                client = paramiko.SSHClient()
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                client.connect(
                    hostname=cred["host"], port=cred["port"],
                    username=cred["user"], password=cred["pass"],
                    timeout=15, banner_timeout=30, auth_timeout=30,
                    allow_agent=False, look_for_keys=False,
                )
                transport = client.get_transport()
                if transport:
                    transport.set_keepalive(30)
                entry["client"] = client
                print(f"[SSH] 连接成功 {host_id} ({cred['host']}:{cred['port']})", flush=True)
                return client
            except Exception as e:
                last_err = e
                if attempt < SSH_MAX_RETRIES - 1:
                    wait = SSH_BACKOFF_BASE ** (attempt + 1)
                    print(f"[SSH] {host_id} 连接失败(尝试 {attempt+1}/{SSH_MAX_RETRIES})，{wait}s后重试: {e}", flush=True)
                    time.sleep(wait)
        raise ConnectionError(f"SSH 连接失败 {host_id} ({SSH_MAX_RETRIES}次重试): {last_err}")


def reset_host_client(host_id: str, reason: str = ""):
    """重置一台非主主机的连接"""
    with _extra_hosts_lock:
        entry = _extra_hosts.get(host_id)
    if entry:
        with entry["lock"]:
            if entry["client"]:
                try:
                    entry["client"].close()
                except Exception:
                    pass
                entry["client"] = None
    if reason:
        print(f"[SSH] {host_id} 连接重置: {reason}", flush=True)


def host_exec(cmd, host_id: str, timeout=10):
    """在指定非主主机上执行命令（主主机请继续使用 ssh_exec）"""
    client = get_host_client(host_id)
    try:
        stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
        return stdout.read().decode("utf-8", errors="replace")
    except Exception as e:
        err_str = str(e).lower()
        if any(k in err_str for k in ("broken pipe", "connection reset", "eof", "timeout", "channel")):
            reset_host_client(host_id, f"命令执行失败: {e}")
        raise


def list_hosts() -> list:
    """返回主机配置与状态概览（供 API / 前端使用）"""
    hosts = []
    for h in load_hosts_config():
        item = {
            "id": h.get("id"), "name": h.get("name"), "gpu": h.get("gpu", "none"),
            "enabled": bool(h.get("enabled", False)),
            "primary": bool(h.get("primary", False)),
        }
        if item["primary"]:
            item["ssh"] = {"status": ssh_state["status"], "last_error": ssh_state["last_error"]}
        hosts.append(item)
    return hosts


def primary_host_id() -> str:
    """主主机 id（无 hosts.json 时回退 'spark'）"""
    for h in load_hosts_config():
        if h.get("primary"):
            return h["id"]
    return "spark"


def exec_on(host_id: str, cmd: str, timeout=10):
    """在指定主机上执行命令（按主机路由到对应 SSH 连接）"""
    if not host_id or host_id == primary_host_id():
        return ssh_exec(cmd, timeout=timeout)
    return host_exec(cmd, host_id, timeout=timeout)
