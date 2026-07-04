#!/usr/bin/env python3
"""
Spark 服务器健康监控 + 模型管理 + LiteLLM 状态面板
- 后台线程每 3 秒用 paramiko SSH 采集系统状态
- 模型管理：列出可用模型、启动、停止、切换
- LiteLLM 状态：健康检查、模型列表、进程状态
- 服务管理：重启 LiteLLM、重启 vLLM 容器、查看日志
- 单一 HTML 仪表盘（暗色玻璃拟态 UI）
"""

import http.server
import json
import os
import re
import threading
import time
import socketserver
from datetime import datetime

import paramiko

# ============ 配置 ============
SSH_HOST = os.environ.get("SPARK_SSH_HOST", "73.237.141.115")
SSH_PORT = int(os.environ.get("SPARK_SSH_PORT", "1919"))
SSH_USER = os.environ.get("SPARK_SSH_USER", "nvdspk01")
SSH_PASS = os.environ.get("SPARK_SSH_PASS", "***REMOVED-LEAKED-PASSWORD***")
COLLECT_INTERVAL = 3
HTTP_PORT = int(os.environ.get("SPARK_HTTP_PORT", "8888"))
MODELS_CONFIG = os.environ.get("SPARK_MODELS_CONFIG", os.path.expanduser("~/.qclaw/workspace/spark-monitor/config/models.json"))

# ============ 全局状态 ============
cache = {
    "data": None,
    "last_collect_at": 0,
    "collect_count": 0,
    "fail_count": 0,
    "status": "starting",
    "last_error": "",
}
cache_lock = threading.Lock()

models_state = {
    "models": [],
    "active_model": None,
    "last_update": 0,
}
models_lock = threading.Lock()

litellm_state = {
    "healthy_count": 0,
    "unhealthy_count": 0,
    "models": [],
    "running": False,
    "pid": None,
    "last_update": 0,
}
litellm_lock = threading.Lock()

service_logs = {
    "litellm": [],
    "vllm": [],
    "docker": [],
}
logs_lock = threading.Lock()

ssh_client = None
ssh_lock = threading.Lock()


# ============ SSH 连接管理 ============
def get_ssh_client():
    global ssh_client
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

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=SSH_HOST,
            port=SSH_PORT,
            username=SSH_USER,
            password=SSH_PASS,
            timeout=15,
            banner_timeout=30,
            auth_timeout=30,
            allow_agent=False,
            look_for_keys=False,
        )
        ssh_client = client
        print(f"[SSH] 连接成功 {SSH_HOST}:{SSH_PORT}", flush=True)
        return client


def ssh_exec(cmd, timeout=10):
    """Execute a command via SSH and return stdout string."""
    client = get_ssh_client()
    stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    return stdout.read().decode("utf-8", errors="replace")


# ============ 模型配置加载 ============
def load_models_config():
    if not os.path.exists(MODELS_CONFIG):
        return []
    with open(MODELS_CONFIG, "r") as f:
        config = json.load(f)
    return config.get("models", [])


# ============ 系统数据采集 ============
COLLECT_CMD = r"""bash -c '
OUT=$(mktemp)
{
  echo "===HOSTNAME==="
  hostname
  echo "===UPTIME==="
  uptime
  echo "===LOAD==="
  cat /proc/loadavg
  echo "===MEM==="
  free -m
  echo "===DISK==="
  df -h / | tail -1
  echo "===GPU==="
  nvidia-smi --query-gpu=index,name,temperature.gpu,utilization.gpu,utilization.memory,memory.used,memory.total,power.draw --format=csv,noheader 2>/dev/null
  echo "===GPU_PROC==="
  nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader 2>/dev/null || echo "none"
  echo "===THERMAL==="
  for z in /sys/class/thermal/thermal_zone*/temp; do echo "$z $(cat $z 2>/dev/null)"; done | head -8
  echo "===TOP==="
  ps -eo pid,user,pcpu,pmem,comm --sort=-pcpu | head -11
  echo "===DOCKER==="
  docker ps --format "{{.Names}}|{{.Status}}|{{.Image}}" 2>/dev/null
  echo "===END==="
} > $OUT 2>&1
cat $OUT
rm -f $OUT
'
"""


def parse_raw(text: str) -> dict:
    result = {
        "hostname": "",
        "uptime": "",
        "load": [],
        "mem": {"total": 0, "used": 0, "free": 0, "avail": 0, "percent": 0},
        "disk": {"total": "0", "used": "0", "avail": "0", "percent": 0},
        "gpu": {"index": 0, "name": "N/A", "temp": 0, "util": 0, "mem_util": 0,
                "mem_used": "N/A", "mem_total": "N/A", "power": 0},
        "gpu_procs": [],
        "thermal": [],
        "top_procs": [],
        "docker": [],
    }

    sections = {}
    current = None
    buf = []
    for line in text.splitlines():
        m = re.match(r"^===([A-Z_]+)===$", line)
        if m:
            if current:
                sections[current] = "\n".join(buf).strip()
            current = m.group(1)
            buf = []
        else:
            buf.append(line)
    if current:
        sections[current] = "\n".join(buf).strip()

    if "HOSTNAME" in sections:
        result["hostname"] = sections["HOSTNAME"].strip()

    if "UPTIME" in sections:
        result["uptime"] = sections["UPTIME"].strip()

    if "LOAD" in sections:
        parts = sections["LOAD"].split()
        result["load"] = [float(p) for p in parts[:3] if re.match(r"^[\d.]+$", p)]

    if "MEM" in sections:
        for line in sections["MEM"].splitlines():
            if line.startswith("Mem:"):
                cols = line.split()
                if len(cols) >= 7:
                    result["mem"] = {
                        "total": int(cols[1]),
                        "used": int(cols[2]),
                        "free": int(cols[3]),
                        "avail": int(cols[6]),
                        "percent": round(int(cols[2]) / int(cols[1]) * 100, 1) if int(cols[1]) > 0 else 0,
                    }
                break

    if "DISK" in sections:
        cols = sections["DISK"].split()
        if len(cols) >= 5:
            pct = 0
            try:
                pct = int(cols[4].rstrip("%"))
            except ValueError:
                pass
            result["disk"] = {
                "total": cols[1], "used": cols[2], "avail": cols[3], "percent": pct,
            }

    # GPU: 0, NVIDIA GB10, 43, 0 %, 0 %, [N/A], [N/A], 11.14 W
    if "GPU" in sections:
        line = sections["GPU"].strip()
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 8:
            def to_num(s, default=0):
                s = re.sub(r"[^\d.]", "", s)
                try:
                    return float(s)
                except ValueError:
                    return default

            mem_used = parts[5] if parts[5] != '[N/A]' else '共享'
            mem_total = parts[6] if parts[6] != '[N/A]' else '共享'

            result["gpu"] = {
                "index": int(parts[0]) if parts[0].isdigit() else 0,
                "name": parts[1],
                "temp": to_num(parts[2]),
                "util": to_num(parts[3]),
                "mem_util": to_num(parts[4]),
                "mem_used": mem_used,
                "mem_total": mem_total,
                "power": to_num(parts[7]),
            }
        elif len(parts) >= 5:
            # Fallback: fewer fields
            def to_num(s, default=0):
                s = re.sub(r"[^\d.]", "", s)
                try:
                    return float(s)
                except ValueError:
                    return default

            result["gpu"] = {
                "index": int(parts[0]) if parts[0].isdigit() else 0,
                "name": parts[1],
                "temp": to_num(parts[2]) if len(parts) > 2 else 0,
                "util": to_num(parts[3]) if len(parts) > 3 else 0,
                "mem_util": 0,
                "mem_used": '共享',
                "mem_total": '共享',
                "power": to_num(parts[4]) if len(parts) > 4 else 0,
            }

    if "GPU_PROC" in sections:
        for line in sections["GPU_PROC"].splitlines():
            line = line.strip()
            if not line or line == "none":
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3:
                result["gpu_procs"].append({"pid": parts[0], "name": parts[1], "mem": parts[2]})

    if "THERMAL" in sections:
        for line in sections["THERMAL"].splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 2:
                try:
                    temp_c = int(parts[1]) / 1000
                    zone = parts[0].split("/")[-2] if "/" in parts[0] else parts[0]
                    result["thermal"].append({"zone": zone, "temp": round(temp_c, 1)})
                except (ValueError, IndexError):
                    pass

    if "TOP" in sections:
        for line in sections["TOP"].splitlines()[1:]:
            cols = line.split()
            if len(cols) >= 5:
                try:
                    result["top_procs"].append({
                        "pid": cols[0], "user": cols[1],
                        "cpu": float(cols[2]), "mem": float(cols[3]),
                        "cmd": " ".join(cols[4:]),
                    })
                except (ValueError, IndexError):
                    pass

    if "DOCKER" in sections:
        for line in sections["DOCKER"].splitlines():
            line = line.strip()
            if not line or "|" not in line:
                continue
            parts = line.split("|")
            if len(parts) >= 3:
                result["docker"].append({"name": parts[0], "status": parts[1], "image": parts[2]})

    return result


def collect_loop():
    """系统数据采集线程"""
    while True:
        try:
            raw = ssh_exec(COLLECT_CMD, timeout=10)
            parsed = parse_raw(raw)

            with cache_lock:
                cache["data"] = parsed
                cache["status"] = "ok"
                cache["last_collect_at"] = time.time()
                cache["collect_count"] += 1
                cache["last_error"] = ""

        except Exception as e:
            with cache_lock:
                cache["fail_count"] += 1
                cache["status"] = "error"
                cache["last_error"] = str(e)[:200]
            print(f"[COLLECT] ERROR: {e}", flush=True)
            global ssh_client
            with ssh_lock:
                if ssh_client:
                    try:
                        ssh_client.close()
                    except Exception:
                        pass
                    ssh_client = None

        time.sleep(COLLECT_INTERVAL)


# ============ 模型管理 ============
def model_status_loop():
    """定期检查模型运行状态"""
    while True:
        try:
            models = load_models_config()
            if not models:
                time.sleep(10)
                continue

            updated_models = []
            active = None

            for model in models:
                backends = model.get("backends", {})
                backend_statuses = {}

                for b_name, b_cfg in backends.items():
                    try:
                        port = b_cfg.get("port")
                        container = b_cfg.get("container_name", "")
                        if not port:
                            backend_statuses[b_name] = False
                            continue

                        # Check container is running
                        docker_check = ssh_exec(
                            f"docker ps --filter name={container} --format '{{{{.Names}}}}' 2>/dev/null",
                            timeout=5
                        )
                        container_running = container in docker_check.strip()

                        # API check: vLLM /v1/models returns JSON with 'data'
                        api_ok = False
                        if container_running:
                            try:
                                api_resp = ssh_exec(
                                    f"curl -s -m 3 http://localhost:{port}/v1/models 2>/dev/null",
                                    timeout=5
                                )
                                api_ok = '"data"' in api_resp and '"id"' in api_resp
                            except Exception:
                                pass

                        backend_statuses[b_name] = container_running and api_ok
                    except Exception:
                        backend_statuses[b_name] = False

                any_running = any(backend_statuses.values())
                running_backend = next((b for b, s in backend_statuses.items() if s), None)

                model_status = {
                    **model,
                    "status": "running" if any_running else "stopped",
                    "active_backend": running_backend,
                    "backend_statuses": backend_statuses,
                }
                updated_models.append(model_status)

                if any_running and active is None:
                    active = model["id"]

            with models_lock:
                models_state["models"] = updated_models
                models_state["active_model"] = active
                models_state["last_update"] = time.time()

        except Exception as e:
            print(f"[MODEL] ERROR: {e}", flush=True)

        time.sleep(10)


# ============ LiteLLM 状态采集 ============
def litellm_status_loop():
    """定期检查 LiteLLM 状态"""
    while True:
        try:
            # Check if LiteLLM process is running
            ps_out = ssh_exec("ps aux | grep litellm | grep -v grep | head -3", timeout=5)
            litellm_running = "litellm" in ps_out
            pid = None
            if litellm_running:
                for line in ps_out.splitlines():
                    cols = line.split()
                    if len(cols) > 1 and "litellm" in line:
                        pid = cols[1]
                        break

            # Get health
            models_list = []
            healthy_count = 0
            unhealthy_count = 0

            if litellm_running:
                try:
                    # LiteLLM 关闭了认证，不需要 Authorization header
                    health_raw = ssh_exec(
                        "curl -s -m 5 http://127.0.0.1:4000/health 2>/dev/null",
                        timeout=8
                    )
                    health = json.loads(health_raw)
                    healthy_count = health.get("healthy_count", 0)
                    unhealthy_count = health.get("unhealthy_count", 0)
                except Exception:
                    pass

                try:
                    models_raw = ssh_exec(
                        "curl -s -m 5 http://127.0.0.1:4000/v1/models 2>/dev/null",
                        timeout=8
                    )
                    models_data = json.loads(models_raw)
                    models_list = [m.get("id", "?") for m in models_data.get("data", [])]
                except Exception:
                    pass

            with litellm_lock:
                litellm_state["running"] = litellm_running
                litellm_state["pid"] = pid
                litellm_state["healthy_count"] = healthy_count
                litellm_state["unhealthy_count"] = unhealthy_count
                litellm_state["models"] = models_list
                litellm_state["last_update"] = time.time()

        except Exception as e:
            print(f"[LITELLM] ERROR: {e}", flush=True)

        time.sleep(15)


# ============ 服务管理操作 ============
def restart_litellm() -> dict:
    """重启 LiteLLM"""
    try:
        ssh_exec("pkill -f 'litellm --config' 2>/dev/null; sleep 2", timeout=10)
        ssh_exec("nohup /home/nvdspk01/miniconda3/bin/litellm --config /tmp/litellm_config.yaml --port 4000 --host 0.0.0.0 > /tmp/litellm.log 2>&1 &", timeout=10)
        return {"success": True, "message": "LiteLLM 正在重启..."}
    except Exception as e:
        return {"success": False, "error": str(e)}


def restart_vllm() -> dict:
    """重启 vLLM Docker 容器"""
    try:
        # 先查当前运行的容器名
        containers = ssh_exec("docker ps --format '{{.Names}}' 2>/dev/null", timeout=5)
        running = [c.strip() for c in containers.splitlines() if c.strip()]
        if not running:
            return {"success": False, "error": "没有运行中的 vLLM 容器"}
        # 重启第一个找到的
        container = running[0]
        ssh_exec(f"docker restart {container} 2>&1", timeout=15)
        return {"success": True, "message": f"vLLM 容器 {container} 正在重启（约 3-5 分钟加载模型）..."}
    except Exception as e:
        return {"success": False, "error": str(e)}


def get_service_log(service: str, lines: int = 20) -> dict:
    """获取服务日志"""
    try:
        if service == "litellm":
            log = ssh_exec(f"tail -{lines} /tmp/litellm.log 2>&1", timeout=5)
        elif service == "vllm":
            log = ssh_exec(f"docker logs qwen36-27b --tail {lines} 2>&1", timeout=5)
        elif service == "docker":
            log = ssh_exec("docker ps -a --format '{{.Names}} | {{.Status}} | {{.Image}}' 2>&1", timeout=5)
        else:
            return {"success": False, "error": f"Unknown service: {service}"}
        return {"success": True, "log": log}
    except Exception as e:
        return {"success": False, "error": str(e)}


def test_inference(prompt: str, model: str = "qwen36-nvfp4") -> dict:
    """在服务器上测试推理（通过 LiteLLM 端口 4000）"""
    try:
        # 转义 prompt 中的特殊字符
        safe_prompt = prompt.replace("'", "'\\''")
        cmd = (
            f"curl -s -m 30 http://127.0.0.1:4000/v1/chat/completions "
            f"-H 'Content-Type: application/json' "
            f"-d '{{\"model\":\"{model}\",\"messages\":[{{\"role\":\"user\",\"content\":\"{safe_prompt}\"}}],\"max_tokens\":100}}'"
        )
        raw = ssh_exec(cmd, timeout=35)
        data = json.loads(raw)
        if "error" in data:
            return {"success": False, "error": data["error"]}
        text = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        usage = data.get("usage", {})
        return {
            "success": True,
            "response": text[:500],
            "input_tokens": usage.get("prompt_tokens", 0),
            "output_tokens": usage.get("completion_tokens", 0),
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def start_model(model_id: str, backend: str = None) -> dict:
    models = load_models_config()
    model = next((m for m in models if m["id"] == model_id), None)
    if not model:
        return {"success": False, "error": f"Model {model_id} not found"}

    if not backend:
        backend = model.get("default_backend", "vllm")

    backends = model.get("backends", {})
    if backend not in backends:
        return {"success": False, "error": f"Backend {backend} not supported"}

    backend_cfg = backends[backend]
    try:
        # Docker launch_cmd 本身就是 docker run -d，不需要 nohup
        launch_cmd = backend_cfg['launch_cmd']
        if not launch_cmd.startswith("docker run"):
            launch_cmd = f"nohup {launch_cmd} > /tmp/{model_id}-{backend}.log 2>&1 &"
        ssh_exec(launch_cmd, timeout=15)
        return {"success": True, "message": f"Model {model_id} starting with {backend}...", "backend": backend}
    except Exception as e:
        return {"success": False, "error": str(e)}


def stop_model(model_id: str) -> dict:
    models = load_models_config()
    model = next((m for m in models if m["id"] == model_id), None)
    if not model:
        return {"success": False, "error": f"Model {model_id} not found"}

    try:
        for b_name, b_cfg in model.get("backends", {}).items():
            try:
                ssh_exec(b_cfg.get("stop_cmd", "true"), timeout=10)
            except Exception:
                pass
        return {"success": True, "message": f"Model {model_id} stopped"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def switch_model(model_id: str, backend: str = None) -> dict:
    models = load_models_config()
    target = next((m for m in models if m["id"] == model_id), None)
    if not target:
        return {"success": False, "error": f"Model {model_id} not found"}

    if not backend:
        backend = target.get("default_backend", "vllm")

    target_backends = target.get("backends", {})
    if backend not in target_backends:
        return {"success": False, "error": f"Backend {backend} not supported"}

    try:
        for m in models:
            if m["id"] != model_id:
                for b_name, b_cfg in m.get("backends", {}).items():
                    try:
                        ssh_exec(b_cfg.get("stop_cmd", "true"), timeout=5)
                    except Exception:
                        pass

        for b_name, b_cfg in target_backends.items():
            if b_name != backend:
                try:
                    ssh_exec(b_cfg.get("stop_cmd", "true"), timeout=5)
                except Exception:
                    pass

        time.sleep(2)
        target_cfg = target_backends[backend]
        launch_cmd = target_cfg['launch_cmd']
        if not launch_cmd.startswith("docker run"):
            log_file = f"/tmp/{model_id}-{backend}.log"
            launch_cmd = f"nohup {launch_cmd} > {log_file} 2>&1 &"
        ssh_exec(launch_cmd, timeout=15)
        return {"success": True, "message": f"Switching to {model_id} ({backend})...", "backend": backend}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ============ HTML 仪表盘 ============
DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>⚡ Spark 服务器监控</title>
<style>
:root {
    --bg: #0a0a0f;
    --card-bg: rgba(20,20,30,0.85);
    --card-border: rgba(80,80,120,0.25);
    --accent: #76b900;
    --accent-glow: rgba(118,185,0,0.15);
    --blue: #0096ff;
    --blue-glow: rgba(0,150,255,0.12);
    --warn: #ffb400;
    --err: #ff5050;
    --text: #e0e0e0;
    --text-dim: #888;
    --text-faint: #555;
    --radius: 14px;
    --glass-blur: blur(12px);
}
* { box-sizing: border-box; margin:0; padding:0; }
body {
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Helvetica Neue", Arial, sans-serif;
    background: var(--bg);
    background-image: radial-gradient(ellipse at top, rgba(118,185,0,0.04), transparent 50%),
                      radial-gradient(ellipse at bottom, rgba(0,150,255,0.03), transparent 50%);
    color: var(--text);
    padding: 16px;
    min-height: 100vh;
    -webkit-font-smoothing: antialiased;
}
.container { max-width: 1400px; margin: 0 auto; }

/* Header */
header {
    display: flex; justify-content: space-between; align-items: center;
    padding: 18px 28px;
    background: var(--card-bg);
    backdrop-filter: var(--glass-blur);
    border-radius: var(--radius);
    margin-bottom: 20px;
    border: 1px solid var(--card-border);
    box-shadow: 0 4px 24px rgba(0,0,0,0.3);
}
h1 { font-size: 22px; font-weight: 700; letter-spacing: -0.3px; }
h1 .icon { color: var(--accent); }
.subtitle { color: var(--text-dim); font-size: 12px; margin-top: 3px; }

.badge {
    padding: 7px 16px; border-radius: 20px; font-size: 12px;
    font-weight: 600; letter-spacing: 0.3px;
    display: flex; align-items: center; gap: 6px;
}
.badge-ok { background: var(--accent-glow); color: var(--accent); border: 1px solid rgba(118,185,0,0.3); }
.badge-err { background: rgba(255,80,80,0.12); color: var(--err); border: 1px solid rgba(255,80,80,0.3); }
.badge-wait { background: rgba(255,180,0,0.12); color: var(--warn); border: 1px solid rgba(255,180,0,0.3); }
.badge-dot {
    width: 7px; height: 7px; border-radius: 50%;
    animation: pulse 2s infinite;
}
.badge-ok .badge-dot { background: var(--accent); }
.badge-err .badge-dot { background: var(--err); }
.badge-wait .badge-dot { background: var(--warn); }
@keyframes pulse { 0%,100%{opacity:1} 50%{opacity:0.4} }

/* Grid */
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; }
.full-width { grid-column: 1 / -1; }

/* Card */
.card {
    background: var(--card-bg);
    backdrop-filter: var(--glass-blur);
    border: 1px solid var(--card-border);
    border-radius: var(--radius);
    padding: 18px 20px;
    box-shadow: 0 2px 16px rgba(0,0,0,0.2);
    transition: border-color 0.3s, box-shadow 0.3s;
}
.card:hover { border-color: rgba(100,100,140,0.4); }
.card-title {
    font-size: 11px; text-transform: uppercase; letter-spacing: 1.2px;
    color: var(--text-dim); margin-bottom: 12px;
    display: flex; align-items: center; gap: 6px;
}
.metric { font-size: 30px; font-weight: 700; font-variant-numeric: tabular-nums; }
.metric-unit { font-size: 14px; color: var(--text-dim); font-weight: 400; margin-left: 2px; }
.metric-sub { font-size: 12px; color: var(--text-dim); margin-top: 3px; }
.bar { width:100%; height:5px; background:rgba(40,40,60,0.6); border-radius:3px; margin-top:8px; overflow:hidden; }
.bar-fill { height:100%; border-radius:3px; transition: width 0.5s ease; background: linear-gradient(90deg,var(--accent),#4a8a00); }
.bar-fill.warn { background: linear-gradient(90deg,var(--warn),#cc8800); }
.bar-fill.crit { background: linear-gradient(90deg,var(--err),#cc0000); }

/* GPU card special */
.gpu-card {
    background: linear-gradient(135deg, rgba(20,20,30,0.9) 0%, rgba(10,30,10,0.85) 100%);
    border-color: rgba(118,185,0,0.2);
}
.gpu-card .metric { color: var(--accent); }
.gpu-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(120px,1fr)); gap:16px; }

/* Model items */
.model-item {
    display: flex; justify-content: space-between; align-items: center;
    padding: 12px 14px; background: rgba(20,20,35,0.6);
    border-radius: 10px; margin-bottom: 8px;
    border: 1px solid rgba(60,60,90,0.2);
    transition: all 0.25s;
}
.model-item.active {
    border-color: rgba(118,185,0,0.4);
    background: rgba(118,185,0,0.04);
    box-shadow: 0 0 12px rgba(118,185,0,0.08);
}
.model-item:hover { border-color: rgba(100,100,140,0.4); background: rgba(30,30,45,0.7); }
.model-info { flex: 1; min-width: 0; }
.model-name { font-size: 14px; font-weight: 600; display: flex; align-items: center; gap: 6px; }
.model-desc { font-size: 12px; color: var(--text-dim); margin-top: 2px; }
.model-meta { font-size: 11px; color: var(--text-faint); margin-top: 4px; font-family: "SF Mono", monospace; }
.model-actions { display: flex; gap: 6px; flex-shrink: 0; }
.status-dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.status-dot.running { background: var(--accent); box-shadow: 0 0 8px rgba(118,185,0,0.6); animation: pulse 2s infinite; }
.status-dot.stopped { background: #444; }

/* Backend selector */
.backend-selector { display: inline-flex; gap: 3px; margin-top: 6px; background: rgba(10,10,20,0.6); padding: 2px; border-radius: 6px; }
.backend-opt {
    padding: 4px 10px; font-size: 11px; font-weight: 600;
    border-radius: 4px; cursor: pointer; transition: all 0.2s;
    color: var(--text-dim); background: transparent; border: none;
}
.backend-opt:hover { color: var(--text); }
.backend-opt.selected { background: rgba(0,150,255,0.2); color: var(--blue); }
.backend-opt.running { background: rgba(118,185,0,0.15); color: var(--accent); }
.backend-tag {
    display: inline-block; padding: 2px 8px; font-size: 10px; font-weight: 600;
    border-radius: 4px; text-transform: uppercase;
}
.backend-tag.vllm { background: rgba(118,185,0,0.12); color: var(--accent); }
.backend-tag.sglang { background: rgba(255,150,0,0.12); color: #ff9600; }

/* Buttons */
.btn {
    padding: 6px 14px; border-radius: 8px; border: none;
    font-size: 12px; font-weight: 600; cursor: pointer;
    transition: all 0.15s; white-space: nowrap;
}
.btn-start { background: rgba(118,185,0,0.15); color: var(--accent); }
.btn-start:hover { background: rgba(118,185,0,0.3); }
.btn-stop { background: rgba(255,80,80,0.12); color: var(--err); }
.btn-stop:hover { background: rgba(255,80,80,0.25); }
.btn-switch { background: rgba(0,150,255,0.15); color: var(--blue); }
.btn-switch:hover { background: rgba(0,150,255,0.3); }
.btn-action { background: rgba(100,100,140,0.15); color: var(--text-dim); }
.btn-action:hover { background: rgba(100,100,140,0.3); color: var(--text); }
.btn:disabled { opacity: 0.4; cursor: not-allowed; }

/* LiteLLM panel */
.litellm-card { border-color: rgba(0,150,255,0.2); }
.litellm-status {
    display: flex; align-items: center; gap: 12px; margin-bottom: 12px;
}
.litellm-models { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.model-chip {
    padding: 4px 10px; background: rgba(0,150,255,0.08); border: 1px solid rgba(0,150,255,0.2);
    border-radius: 6px; font-size: 11px; font-family: "SF Mono", monospace; color: var(--blue);
}

/* Service actions */
.service-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.log-viewer {
    margin-top: 12px; padding: 12px; background: rgba(5,5,10,0.8);
    border-radius: 8px; border: 1px solid rgba(60,60,90,0.3);
    font-family: "SF Mono", "Monaco", monospace; font-size: 11px;
    color: #aaa; max-height: 200px; overflow-y: auto; white-space: pre-wrap;
    word-break: break-all;
}

/* Tables */
table { width:100%; border-collapse: collapse; font-size: 13px; }
th { text-align:left; padding:6px 5px; color:var(--text-dim); font-weight:500; font-size:11px; text-transform:uppercase; }
td { padding:6px 5px; border-top:1px solid rgba(40,40,60,0.4); font-variant-numeric: tabular-nums; }
.proc-cmd { font-family: "SF Mono", monospace; font-size:12px; color:var(--accent); }
.proc-cpu { color:var(--warn); font-weight:600; }

/* Thermal */
.thermal-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(95px,1fr)); gap:7px; }
.thermal-item {
    background: rgba(20,20,35,0.5); border-radius: 8px; padding: 8px;
    text-align: center; border: 1px solid rgba(50,50,70,0.2);
}
.thermal-temp { font-size: 16px; font-weight: 700; margin-top: 3px; }
.thermal-zone { font-size: 10px; color: var(--text-dim); text-transform: uppercase; }
.temp-cool { color: var(--accent); }
.temp-warm { color: var(--warn); }
.temp-hot { color: var(--err); }

/* Docker */
.docker-item {
    display: flex; justify-content: space-between; align-items: center;
    padding: 8px 10px; background: rgba(20,20,35,0.5); border-radius: 8px;
    margin-bottom: 5px; font-size: 13px;
}
.docker-name { color: var(--accent); font-family: "SF Mono", monospace; }
.docker-status { color: var(--text-dim); font-size: 11px; }
.docker-image { color: var(--text-faint); font-size: 11px; font-family: "SF Mono", monospace; }
.docker-empty { color: var(--text-faint); font-style: italic; padding: 12px; text-align: center; }

/* Refresh */
.refresh-time { color: var(--text-faint); font-size: 11px; text-align: center; margin-top: 16px; }

/* Tab system */
.tabs { display: flex; gap: 4px; margin-bottom: 12px; }
.tab {
    padding: 6px 14px; font-size: 12px; font-weight: 600;
    border-radius: 8px 8px 0 0; cursor: pointer; transition: all 0.2s;
    background: rgba(20,20,35,0.4); color: var(--text-dim);
    border: 1px solid transparent; border-bottom: none;
}
.tab:hover { color: var(--text); }
.tab.active { background: rgba(20,20,35,0.8); color: var(--accent); border-color: var(--card-border); }
.tab-content { display: none; }
.tab-content.active { display: block; }

/* Inference test */
.inference-box {
    display: flex; gap: 8px; margin-bottom: 10px;
}
.inference-input {
    flex: 1; padding: 8px 12px; background: rgba(10,10,20,0.6);
    border: 1px solid rgba(60,60,90,0.3); border-radius: 8px;
    color: var(--text); font-size: 13px; font-family: inherit;
}
.inference-input:focus { outline: none; border-color: rgba(0,150,255,0.4); }
.inference-result {
    padding: 10px; background: rgba(5,5,10,0.6); border-radius: 8px;
    border: 1px solid rgba(60,60,90,0.2); font-size: 13px;
    margin-top: 8px; white-space: pre-wrap;
}
.inference-meta { font-size: 11px; color: var(--text-dim); margin-top: 4px; }

/* Responsive */
@media (max-width: 768px) {
    .grid { grid-template-columns: 1fr; }
    .metric { font-size: 24px; }
    header { flex-direction: column; gap: 10px; }
}
</style>
</head>
<body>
<div class="container">
<header>
    <div>
        <h1><span class="icon">⚡</span> Spark 服务器监控</h1>
        <div class="subtitle" id="host-info">NVIDIA DGX Spark</div>
    </div>
    <div><span class="badge badge-wait" id="badge"><span class="badge-dot"></span> 连接中</span></div>
</header>

<div class="grid">
    <!-- GPU 状态 -->
    <div class="card gpu-card full-width">
        <div class="card-title">🎮 GPU 状态</div>
        <div class="gpu-grid">
            <div>
                <div class="metric" id="gpu-name" style="font-size:18px;">—</div>
                <div class="metric-sub" id="gpu-idx">GPU 0</div>
            </div>
            <div>
                <div class="metric"><span id="gpu-temp">—</span><span class="metric-unit">°C</span></div>
                <div class="metric-sub">温度</div>
            </div>
            <div>
                <div class="metric"><span id="gpu-util">—</span><span class="metric-unit">%</span></div>
                <div class="metric-sub">核心利用率</div>
                <div class="bar"><div class="bar-fill" id="gpu-util-bar" style="width:0%"></div></div>
            </div>
            <div>
                <div class="metric"><span id="gpu-power">—</span><span class="metric-unit">W</span></div>
                <div class="metric-sub">功耗</div>
            </div>
            <div>
                <div class="metric" style="font-size:16px;" id="gpu-mem">— / —</div>
                <div class="metric-sub">显存 (GB10 统一内存)</div>
            </div>
        </div>
    </div>

    <!-- 模型管理 -->
    <div class="card full-width">
        <div class="card-title">🤖 模型管理</div>
        <div id="models-list"><div style="color:var(--text-faint); padding:16px; text-align:center;">加载中...</div></div>
    </div>

    <!-- LiteLLM 状态 -->
    <div class="card litellm-card full-width">
        <div class="card-title">🔌 LiteLLM 代理状态</div>
        <div class="litellm-status">
            <span class="badge badge-wait" id="litellm-badge"><span class="badge-dot"></span> 检查中</span>
            <span class="metric-sub" id="litellm-pid">PID: —</span>
            <span class="metric-sub" id="litellm-health">Healthy: —/—</span>
        </div>
        <div class="litellm-models" id="litellm-models"></div>
        <div class="service-actions" style="margin-top:12px;">
            <button class="btn btn-action" onclick="restartService('litellm')">🔄 重启 LiteLLM</button>
            <button class="btn btn-action" onclick="fetchLog('litellm')">📋 查看日志</button>
        </div>
        <div class="log-viewer" id="log-litellm" style="display:none;"></div>
    </div>

    <!-- 服务管理 -->
    <div class="card full-width">
        <div class="card-title">🛠️ 服务管理</div>
        <div class="service-actions">
            <button class="btn btn-action" onclick="restartService('vllm')">🔄 重启 vLLM 容器</button>
            <button class="btn btn-action" onclick="fetchLog('vllm')">📋 vLLM 日志</button>
            <button class="btn btn-action" onclick="fetchLog('docker')">📋 Docker 状态</button>
        </div>
        <div class="log-viewer" id="log-service" style="display:none;"></div>

        <!-- 推理测试 -->
        <div style="margin-top:16px; padding-top:12px; border-top:1px solid rgba(60,60,90,0.2);">
            <div class="card-title">🧪 推理测试</div>
            <div class="inference-box">
                <input class="inference-input" id="infer-prompt" placeholder="输入测试 prompt..." value="reply PONG" onkeydown="if(event.key==='Enter')testInference()" maxlength="500">
                <button class="btn btn-start" onclick="testInference()">发送</button>
            </div>
            <div id="infer-result" style="display:none;"></div>
        </div>
    </div>

    <!-- CPU 负载 -->
    <div class="card">
        <div class="card-title">🖥️ CPU 负载</div>
        <div class="metric" id="load-1">—</div>
        <div class="metric-sub">1 / 5 / 15 分钟</div>
        <div class="bar"><div class="bar-fill" id="load-bar" style="width:0%"></div></div>
        <div class="metric-sub" id="uptime" style="margin-top:8px;">—</div>
    </div>

    <!-- 内存 -->
    <div class="card">
        <div class="card-title">💾 内存</div>
        <div class="metric"><span id="mem-used">—</span><span class="metric-unit" id="mem-unit">GB</span></div>
        <div class="metric-sub"><span id="mem-total">—</span> 总计 · <span id="mem-pct">—</span>%</div>
        <div class="bar"><div class="bar-fill" id="mem-bar" style="width:0%"></div></div>
    </div>

    <!-- 磁盘 -->
    <div class="card">
        <div class="card-title">💿 磁盘</div>
        <div class="metric"><span id="disk-pct">—</span><span class="metric-unit">%</span></div>
        <div class="metric-sub"><span id="disk-used">—</span> / <span id="disk-total">—</span></div>
        <div class="bar"><div class="bar-fill" id="disk-bar" style="width:0%"></div></div>
    </div>

    <!-- CPU 温度 -->
    <div class="card full-width">
        <div class="card-title">🌡️ CPU 温度</div>
        <div class="thermal-grid" id="thermal-grid">
            <div class="thermal-item"><div class="thermal-zone">加载中...</div></div>
        </div>
    </div>

    <!-- Top 进程 -->
    <div class="card full-width">
        <div class="card-title">📊 进程 TOP 10</div>
        <table>
            <thead><tr><th>PID</th><th>用户</th><th>CPU%</th><th>MEM%</th><th>命令</th></tr></thead>
            <tbody id="procs-tbody">
                <tr><td colspan="5" style="text-align:center;color:var(--text-faint);padding:12px;">加载中...</td></tr>
            </tbody>
        </table>
    </div>

    <!-- Docker 容器 -->
    <div class="card full-width">
        <div class="card-title">🐳 Docker 容器</div>
        <div id="docker-list"><div class="docker-empty">加载中...</div></div>
    </div>
</div>
<div class="refresh-time" id="refresh-time">—</div>
</div>

<script>
const fmt = (n,d=1) => n==null?'—':Number(n).toFixed(d);
const intFmt = n => n==null?'—':Math.round(n);
function barClass(pct,w=70,c=90){ return pct>=c?'crit':pct>=w?'warn':''; }

function updateSystemData(data, info) {
    const b = document.getElementById('badge');
    const st = info.status;
    b.className = 'badge badge-' + (st==='ok'?'ok':st==='error'?'err':'wait');
    b.innerHTML = '<span class="badge-dot"></span> ' + (st==='ok'?'在线':st==='error'?'错误':'连接中');

    document.getElementById('host-info').textContent = 'NVIDIA DGX Spark · ' + (data.hostname||'—');

    const g = data.gpu||{};
    document.getElementById('gpu-name').textContent = g.name||'N/A';
    document.getElementById('gpu-idx').textContent = 'GPU ' + (g.index??0);
    document.getElementById('gpu-temp').textContent = intFmt(g.temp);
    document.getElementById('gpu-util').textContent = intFmt(g.util);
    document.getElementById('gpu-util-bar').style.width = (g.util||0)+'%';
    document.getElementById('gpu-util-bar').className = 'bar-fill '+barClass(g.util||0);

    // GB10 unified memory: use system RAM
    const sysMem = data.mem||{};
    if(sysMem.used!==undefined && sysMem.total!==undefined){
        const memUsedGB = (sysMem.used/1024).toFixed(1);
        const memTotalGB = (sysMem.total/1024).toFixed(1);
        document.getElementById('gpu-mem').textContent = memUsedGB+' / '+memTotalGB+' GB';
    } else {
        document.getElementById('gpu-mem').textContent = (g.mem_used||'—')+' / '+(g.mem_total||'—');
    }
    document.getElementById('gpu-power').textContent = fmt(g.power,1);

    const l = data.load||[];
    document.getElementById('load-1').textContent = l.length>=3 ? `${fmt(l[0],2)} / ${fmt(l[1],2)} / ${fmt(l[2],2)}` : '—';
    const lp = Math.min((l[0]||0)*50,100);
    document.getElementById('load-bar').style.width = lp+'%';
    document.getElementById('load-bar').className = 'bar-fill '+barClass(lp);
    document.getElementById('uptime').textContent = '⏱ '+(data.uptime||'—');

    const mem = data.mem||{};
    document.getElementById('mem-used').textContent = fmt(mem.used/1024,1);
    document.getElementById('mem-total').textContent = fmt(mem.total/1024,1)+' GB';
    document.getElementById('mem-pct').textContent = fmt(mem.percent,1);
    document.getElementById('mem-bar').style.width = (mem.percent||0)+'%';
    document.getElementById('mem-bar').className = 'bar-fill '+barClass(mem.percent||0);

    const d = data.disk||{};
    document.getElementById('disk-pct').textContent = d.percent;
    document.getElementById('disk-used').textContent = d.used;
    document.getElementById('disk-total').textContent = d.total;
    document.getElementById('disk-bar').style.width = (d.percent||0)+'%';
    document.getElementById('disk-bar').className = 'bar-fill '+barClass(d.percent||0);

    const tg = document.getElementById('thermal-grid');
    if(data.thermal&&data.thermal.length){
        tg.innerHTML = data.thermal.map(t=>{
            const cls = t.temp<50?'temp-cool':t.temp<70?'temp-warm':'temp-hot';
            return `<div class="thermal-item"><div class="thermal-zone">${t.zone}</div><div class="thermal-temp ${cls}">${fmt(t.temp,1)}°C</div></div>`;
        }).join('');
    }

    const tb = document.getElementById('procs-tbody');
    if(data.top_procs&&data.top_procs.length){
        tb.innerHTML = data.top_procs.map(p=>`
            <tr><td>${p.pid}</td><td>${p.user}</td><td class="proc-cpu">${fmt(p.cpu,1)}</td><td>${fmt(p.mem,1)}</td><td class="proc-cmd">${p.cmd}</td></tr>
        `).join('');
    }

    const dl = document.getElementById('docker-list');
    if(data.docker&&data.docker.length){
        dl.innerHTML = data.docker.map(c=>`
            <div class="docker-item"><div><div class="docker-name">🐳 ${c.name}</div><div class="docker-image">${c.image}</div></div><div class="docker-status">${c.status}</div></div>
        `).join('');
    } else {
        dl.innerHTML='<div class="docker-empty">无运行容器</div>';
    }

    document.getElementById('refresh-time').textContent = '更新于 ' + new Date().toLocaleTimeString('zh-CN') + ' · 采集 #' + (info.collect_count||0);
}

// Model management
const backendSelections = JSON.parse(localStorage.getItem('spark_backend_selections') || '{}');

function selectBackend(modelId, backend) {
    backendSelections[modelId] = backend;
    localStorage.setItem('spark_backend_selections', JSON.stringify(backendSelections));
    document.querySelectorAll(`#model-${modelId} .backend-opt`).forEach(el => {
        el.classList.toggle('selected', el.dataset.backend === backend);
    });
}

function getBackendFor(modelId, model) {
    if (backendSelections[modelId] && model.backends && model.backends[backendSelections[modelId]]) {
        return backendSelections[modelId];
    }
    return model.default_backend || 'vllm';
}

function updateModels(models) {
    const list = document.getElementById('models-list');
    if(!models || !models.length) {
        list.innerHTML = '<div style="color:var(--text-faint); padding:16px; text-align:center;">无可用模型</div>';
        return;
    }

    list.innerHTML = models.map(m => {
        const backends = m.backends || {};
        const backendNames = Object.keys(backends);
        const selectedBackend = getBackendFor(m.id, m);
        const activeBackend = m.active_backend;

        const backendSelector = backendNames.length > 0 ? `
            <div class="backend-selector" id="bs-${m.id}">
                ${backendNames.map(b => {
                    const isSelected = b === selectedBackend;
                    const isRunning = b === activeBackend;
                    const cls = isRunning ? 'running' : (isSelected ? 'selected' : '');
                    return `<button class="backend-opt ${cls}" data-backend="${b}" onclick="selectBackend('${m.id}','${b}')">${b.toUpperCase()}</button>`;
                }).join('')}
            </div>
        ` : '';

        const activeTag = activeBackend ? `<span class="backend-tag ${activeBackend}">${activeBackend.toUpperCase()}</span>` : '';
        const selectedPort = backends[selectedBackend]?.port || '?';
        const selectedContainer = backends[selectedBackend]?.container_name || '?';

        return `
        <div class="model-item ${m.status==='running'?'active':''}" id="model-${m.id}">
            <div class="model-info">
                <div class="model-name">
                    <span class="status-dot ${m.status}"></span>
                    ${m.name}${activeTag}
                </div>
                <div class="model-desc">${m.description||''}</div>
                <div class="model-meta">端口: ${selectedPort} · 容器: ${selectedContainer} · ${m.model_path}</div>
                ${backendSelector}
            </div>
            <div class="model-actions">
                ${m.status==='stopped' ? `
                    <button class="btn btn-switch" onclick="switchModel('${m.id}')">切换</button>
                    <button class="btn btn-start" onclick="startModel('${m.id}')">启动</button>
                ` : ''}
                ${m.status==='running' ? `
                    <button class="btn btn-stop" onclick="stopModel('${m.id}')">停止</button>
                ` : ''}
            </div>
        </div>`;
    }).join('');
}

// LiteLLM status
function updateLiteLLM(state) {
    const badge = document.getElementById('litellm-badge');
    if(state.running) {
        badge.className = 'badge badge-ok';
        badge.innerHTML = '<span class="badge-dot"></span> 运行中';
    } else {
        badge.className = 'badge badge-err';
        badge.innerHTML = '<span class="badge-dot"></span> 未运行';
    }
    document.getElementById('litellm-pid').textContent = 'PID: ' + (state.pid || '—');
    document.getElementById('litellm-health').textContent = `Healthy: ${state.healthy_count}/${state.healthy_count + state.unhealthy_count}`;

    const ml = document.getElementById('litellm-models');
    if(state.models && state.models.length) {
        ml.innerHTML = state.models.map(m => `<span class="model-chip">${m}</span>`).join('');
    } else {
        ml.innerHTML = '<span style="color:var(--text-faint); font-size:12px;">无模型</span>';
    }
}

// API calls
async function switchModel(modelId) {
    const selectedBackend = backendSelections[modelId] || 'vllm';
    if(!confirm(`确认切换到 ${modelId} (${selectedBackend.toUpperCase()})？\n将停止其他运行中模型`)) return;
    const btn = event.target; btn.disabled = true; btn.textContent = '切换中...';
    try {
        const r = await fetch(`/api/models/${modelId}/switch`, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({backend:selectedBackend})});
        const result = await r.json();
        if(result.success) { alert('正在切换...'); setTimeout(fetchModels, 3000); }
        else { alert('失败: ' + result.error); btn.disabled = false; btn.textContent = '切换'; }
    } catch(e) { alert('请求失败: ' + e.message); btn.disabled = false; btn.textContent = '切换'; }
}

async function startModel(modelId) {
    const selectedBackend = backendSelections[modelId] || 'vllm';
    if(!confirm('确认启动 ' + modelId + ' (' + selectedBackend.toUpperCase() + ')？')) return;
    const btn = event.target; btn.disabled = true; btn.textContent = '启动中...';
    try {
        const r = await fetch(`/api/models/${modelId}/start`, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({backend:selectedBackend})});
        const result = await r.json();
        if(result.success) { alert('启动成功!'); setTimeout(fetchModels, 2000); }
        else { alert('失败: ' + result.error); btn.disabled = false; btn.textContent = '启动'; }
    } catch(e) { alert('请求失败: ' + e.message); btn.disabled = false; btn.textContent = '启动'; }
}

async function stopModel(modelId) {
    if(!confirm('确认停止 ' + modelId + '？')) return;
    const btn = event.target; btn.disabled = true; btn.textContent = '停止中...';
    try {
        const r = await fetch(`/api/models/${modelId}/stop`, {method:'POST'});
        const result = await r.json();
        if(result.success) { alert('已停止!'); setTimeout(fetchModels, 2000); }
        else { alert('失败: ' + result.error); btn.disabled = false; btn.textContent = '停止'; }
    } catch(e) { alert('请求失败: ' + e.message); btn.disabled = false; btn.textContent = '停止'; }
}

async function restartService(service) {
    if(!confirm(`确认重启 ${service}？`)) return;
    try {
        const r = await fetch(`/api/service/${service}/restart`, {method:'POST'});
        const result = await r.json();
        alert(result.message || result.error);
    } catch(e) { alert('请求失败: ' + e.message); }
}

async function fetchLog(service) {
    const el = service === 'litellm' ? document.getElementById('log-litellm') : document.getElementById('log-service');
    el.style.display = 'block';
    el.textContent = '加载中...';
    try {
        const r = await fetch(`/api/service/${service}/log`);
        const result = await r.json();
        if(result.success) {
            el.textContent = result.log || '(空)';
            el.scrollTop = el.scrollHeight;
        } else {
            el.textContent = '错误: ' + result.error;
        }
    } catch(e) { el.textContent = '请求失败: ' + e.message; }
}

async function testInference() {
    const prompt = document.getElementById('infer-prompt').value.trim();
    if(!prompt) return;
    const btn = event.target; btn.disabled = true; btn.textContent = '推理中...';
    const el = document.getElementById('infer-result');
    el.style.display = 'block';
    el.innerHTML = '<div class="inference-result" style="color:var(--text-dim);">⏳ 发送中...</div>';
    try {
        const r = await fetch('/api/test', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({prompt})});
        const result = await r.json();
        if(result.success) {
            el.innerHTML = `<div class="inference-result">${escapeHtml(result.response)}</div>
                <div class="inference-meta">Input: ${result.input_tokens} tokens · Output: ${result.output_tokens} tokens</div>`;
        } else {
            el.innerHTML = `<div class="inference-result" style="color:var(--err);">❌ ${escapeHtml(result.error)}</div>`;
        }
    } catch(e) {
        el.innerHTML = `<div class="inference-result" style="color:var(--err);">❌ ${e.message}</div>`;
    }
    btn.disabled = false; btn.textContent = '发送';
}

function escapeHtml(s) { return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }

async function fetchModels() {
    try {
        const r = await fetch('/api/models');
        const d = await r.json();
        updateModels(d.models || []);
    } catch(e) { console.error('Models fetch failed:', e); }
}

async function fetchLiteLLM() {
    try {
        const r = await fetch('/api/litellm');
        const d = await r.json();
        updateLiteLLM(d);
    } catch(e) { console.error('LiteLLM fetch failed:', e); }
}

function fetchData(){
    fetch('/api/status').then(r=>r.json()).then(info=>{
        updateSystemData(info.data||{}, info);
    }).catch(()=>{
        const b=document.getElementById('badge');
        b.className='badge badge-err'; b.innerHTML='<span class="badge-dot"></span> 连接失败';
    });
}

fetchData(); fetchModels(); fetchLiteLLM();
setInterval(fetchData, 3000);
setInterval(fetchModels, 5000);
setInterval(fetchLiteLLM, 10000);
</script>
</body>
</html>
"""


class MonitorHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # Suppress default logging

    def _set_headers(self, content_type="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

    def _read_body(self):
        try:
            cl = int(self.headers.get("Content-Length", 0))
            if cl > 0:
                body = self.rfile.read(cl).decode("utf-8")
                return json.loads(body)
        except Exception:
            pass
        return {}

    def do_GET(self):
        if self.path == "/" or self.path == "/index.html":
            self._set_headers("text/html; charset=utf-8")
            self.wfile.write(DASHBOARD_HTML.encode("utf-8"))

        elif self.path == "/api/status":
            with cache_lock:
                payload = {
                    "data": cache["data"],
                    "status": cache["status"],
                    "last_collect_at": cache["last_collect_at"],
                    "collect_count": cache["collect_count"],
                    "fail_count": cache["fail_count"],
                    "last_error": cache["last_error"],
                }
            self._set_headers()
            self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        elif self.path == "/api/models":
            with models_lock:
                payload = {
                    "models": models_state["models"],
                    "active_model": models_state["active_model"],
                    "last_update": models_state["last_update"],
                }
            self._set_headers()
            self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        elif self.path == "/api/litellm":
            with litellm_lock:
                payload = dict(litellm_state)
            self._set_headers()
            self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        elif self.path.startswith("/api/service/") and self.path.endswith("/log"):
            service = self.path.split("/")[3]
            result = get_service_log(service)
            self._set_headers()
            self.wfile.write(json.dumps(result).encode("utf-8"))

        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        body = self._read_body()
        backend = body.get("backend") if isinstance(body, dict) else None

        if self.path.startswith("/api/models/") and self.path.endswith("/start"):
            model_id = self.path.split("/")[3]
            result = start_model(model_id, backend=backend)
            self._set_headers()
            self.wfile.write(json.dumps(result).encode("utf-8"))

        elif self.path.startswith("/api/models/") and self.path.endswith("/stop"):
            model_id = self.path.split("/")[3]
            result = stop_model(model_id)
            self._set_headers()
            self.wfile.write(json.dumps(result).encode("utf-8"))

        elif self.path.startswith("/api/models/") and self.path.endswith("/switch"):
            model_id = self.path.split("/")[3]
            result = switch_model(model_id, backend=backend)
            self._set_headers()
            self.wfile.write(json.dumps(result).encode("utf-8"))

        elif self.path.startswith("/api/service/") and self.path.endswith("/restart"):
            service = self.path.split("/")[3]
            if service == "litellm":
                result = restart_litellm()
            elif service == "vllm":
                result = restart_vllm()
            else:
                result = {"success": False, "error": f"Unknown service: {service}"}
            self._set_headers()
            self.wfile.write(json.dumps(result).encode("utf-8"))

        elif self.path == "/api/test":
            prompt = body.get("prompt", "reply PONG") if isinstance(body, dict) else "reply PONG"
            result = test_inference(prompt)
            self._set_headers()
            self.wfile.write(json.dumps(result).encode("utf-8"))

        else:
            self.send_response(404)
            self.end_headers()


class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    # 防止慢客户端占用连接
    timeout = 30


def main():
    print("=" * 60, flush=True)
    print("  Spark 服务器监控 v2.1 (Bug修复 + 安全增强)", flush=True)
    print("=" * 60, flush=True)
    print(f"  采集间隔: {COLLECT_INTERVAL}s | HTTP: {HTTP_PORT}", flush=True)
    print(f"  目标: {SSH_HOST}:{SSH_PORT}", flush=True)
    print("=" * 60, flush=True)

    with models_lock:
        models_state["models"] = load_models_config()
    print(f"  ✅ 已加载 {len(models_state['models'])} 个模型配置", flush=True)

    # Start threads
    threading.Thread(target=collect_loop, daemon=True).start()
    threading.Thread(target=model_status_loop, daemon=True).start()
    threading.Thread(target=litellm_status_loop, daemon=True).start()

    server = ThreadedServer(("0.0.0.0", HTTP_PORT), MonitorHandler)
    print(f"  ✅ 监控面板: http://localhost:{HTTP_PORT}/", flush=True)
    print("=" * 60, flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[SHUTDOWN]", flush=True)


if __name__ == "__main__":
    main()
