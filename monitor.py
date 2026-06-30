#!/usr/bin/env python3
"""
Spark 服务器健康监控 + 模型管理面板
- 后台线程每 3 秒用 paramiko SSH 采集系统状态
- 模型管理：列出可用模型、启动、停止、查看状态
- HTTP API 立即返回缓存数据
- 单一 HTML 仪表盘
"""

import http.server
import json
import os
import re
import threading
import time
from datetime import datetime

import paramiko

# ============ 配置 ============
MONITOR_DIR = "/tmp/spark_monitor"
SSH_HOST = "73.237.141.115"
SSH_PORT = 1919
SSH_USER = "nvdspk01"
SSH_PASS = "***REMOVED-LEAKED-PASSWORD***"
COLLECT_INTERVAL = 3
HTTP_PORT = 8888
MODELS_CONFIG = f"{MONITOR_DIR}/models.json"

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
            allow_agent=False,
            look_for_keys=False,
        )
        ssh_client = client
        print(f"[SSH] 连接成功 {SSH_HOST}:{SSH_PORT}", flush=True)
        return client


# ============ 模型配置加载 ============
def load_models_config():
    if not os.path.exists(MODELS_CONFIG):
        return []
    with open(MODELS_CONFIG, "r") as f:
        config = json.load(f)
    return config.get("models", [])


def save_models_config(models):
    config = {"models": models, "default_model": models[0]["id"] if models else ""}
    with open(MODELS_CONFIG, "w") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)


# ============ 系统数据采集 ============
COLLECT_CMD = """bash -c '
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
  # 主机视角（GB10 统一内存 memory 字段可能 N/A）
  nvidia-smi --query-gpu=index,name,temperature.gpu,utilization.gpu,utilization.memory,power.draw --format=csv,noheader 2>/dev/null
  echo "===GPU_MEM==="
  # 容器内视角（能正确看到显存占用）
  docker exec aeon-qwen nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total --format=csv,noheader 2>/dev/null || echo 'container_not_running'
  echo "===GPU_PROCS==="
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

            # 处理 GB10 显存 [N/A] 的情况
            mem_used = parts[5] if parts[5] != '[N/A]' else '共享系统内存'
            mem_total = parts[6] if parts[6] != '[N/A]' else 'N/A'
            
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

    if "GPU_PROCS" in sections:
        for line in sections["GPU_PROCS"].splitlines():
            line = line.strip()
            if not line:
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
            client = get_ssh_client()
            stdin, stdout, stderr = client.exec_command(COLLECT_CMD, timeout=20)
            raw = stdout.read().decode("utf-8", errors="replace")

            parsed = parse_raw(raw)

            with cache_lock:
                cache["data"] = parsed
                cache["status"] = "ok"
                cache["last_collect_at"] = time.time()
                cache["collect_count"] += 1
                cache["last_error"] = ""

            print(f"[COLLECT] #{cache['collect_count']} ok", flush=True)

        except Exception as e:
            with cache_lock:
                cache["fail_count"] += 1
                cache["status"] = "error"
                cache["last_error"] = str(e)[:200]
            print(f"[COLLECT] ERROR: {e}", flush=True)
            global ssh_client
            if ssh_client:
                try:
                    ssh_client.close()
                except Exception:
                    pass
                ssh_client = None

        time.sleep(COLLECT_INTERVAL)


# ============ 模型管理线程 ============
def model_status_loop():
    """定期检查模型运行状态"""
    while True:
        try:
            models = load_models_config()
            if not models:
                time.sleep(10)
                continue

            client = get_ssh_client()

            updated_models = []
            active = None

            for model in models:
                # 正确检查模型是否在运行：检查端口 + 健康检查
                try:
                    # 方法1: 检查端口
                    stdin, stdout, stderr = client.exec_command(
                        f"ss -tlnp 2>/dev/null | grep -q ':{model['port']} '",
                        timeout=5
                    )
                    port_active = stdout.channel.recv_exit_status() == 0

                    # 方法2: 健康检查
                    stdin, stdout, stderr = client.exec_command(
                        f"curl -s -m 3 http://localhost:{model['port']}/health 2>/dev/null | grep -q OK",
                        timeout=5
                    )
                    health_ok = stdout.channel.recv_exit_status() == 0

                    is_running = port_active or health_ok
                except Exception:
                    is_running = False

                model_status = {
                    **model,
                    "status": "running" if is_running else "stopped",
                }
                updated_models.append(model_status)

                if is_running and active is None:
                    active = model["id"]

            with models_lock:
                models_state["models"] = updated_models
                models_state["active_model"] = active
                models_state["last_update"] = time.time()

            print(f"[MODEL] status updated: {len(updated_models)} models, active={active}", flush=True)

        except Exception as e:
            print(f"[MODEL] ERROR: {e}", flush=True)

        time.sleep(10)  # 每 10 秒检查一次


def start_model(model_id: str) -> dict:
    """启动指定模型"""
    models = load_models_config()
    model = next((m for m in models if m["id"] == model_id), None)
    if not model:
        return {"success": False, "error": f"Model {model_id} not found"}

    try:
        client = get_ssh_client()

        # 先停止已运行的模型
        if model.get("stop_cmd"):
            client.exec_command(model["stop_cmd"], timeout=5)

        # 启动模型（后台运行）
        launch_cmd = f"nohup {model['launch_cmd']} > /tmp/{model_id}.log 2>&1 &"
        client.exec_command(launch_cmd, timeout=10)

        return {"success": True, "message": f"Model {model_id} starting..."}
    except Exception as e:
        return {"success": False, "error": str(e)}


def stop_model(model_id: str) -> dict:
    """停止指定模型"""
    models = load_models_config()
    model = next((m for m in models if m["id"] == model_id), None)
    if not model:
        return {"success": False, "error": f"Model {model_id} not found"}

    try:
        client = get_ssh_client()

        if model.get("stop_cmd"):
            client.exec_command(model["stop_cmd"], timeout=10)

        return {"success": True, "message": f"Model {model_id} stopped"}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ============ HTTP 处理器 ============
DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Spark 服务器监控 + 模型管理</title>
<style>
* { box-sizing: border-box; margin:0; padding:0; }
body {
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Helvetica Neue", Arial, sans-serif;
    background: #0a0a0f;
    color: #e0e0e0;
    padding: 20px;
    min-height: 100vh;
}
.container { max-width: 1400px; margin: 0 auto; }
header {
    display: flex; justify-content: space-between; align-items: center;
    padding: 20px 30px;
    background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
    border-radius: 16px; margin-bottom: 24px; border: 1px solid #2a2a3e;
}
h1 { font-size: 24px; font-weight: 700; }
h1 .icon { color: #76b900; }
.subtitle { color: #888; font-size: 13px; margin-top: 4px; }
.badge { padding: 8px 16px; border-radius: 20px; font-size: 12px; font-weight: 600; letter-spacing: 0.5px; }
.badge-ok { background: rgba(118,185,0,0.15); color: #76b900; }
.badge-err { background: rgba(255,80,80,0.15); color: #ff5050; }
.badge-wait { background: rgba(255,180,0,0.15); color: #ffb400; }

.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 18px; }
.card {
    background: #15151f; border: 1px solid #2a2a3e;
    border-radius: 14px; padding: 20px;
}
.card-title { font-size: 11px; text-transform: uppercase; letter-spacing: 1.5px; color: #888; margin-bottom: 10px; }
.metric { font-size: 34px; font-weight: 700; font-variant-numeric: tabular-nums; }
.metric-unit { font-size: 16px; color: #888; font-weight: 400; margin-left: 3px; }
.metric-sub { font-size: 12px; color: #888; margin-top: 4px; }
.bar { width:100%; height:6px; background:#2a2a3e; border-radius:3px; margin-top:10px; overflow:hidden; }
.bar-fill { height:100%; border-radius:3px; transition: width 0.5s; background: linear-gradient(90deg,#76b900,#4a8a00); }
.bar-fill.warn { background: linear-gradient(90deg,#ffb400,#ff8800); }
.bar-fill.crit { background: linear-gradient(90deg,#ff5050,#cc0000); }

.gpu-card { background: linear-gradient(135deg,#1a1a2e 0%,#0d1f0d 100%); border-color: rgba(118,185,0,0.3); }
.gpu-card .metric { color: #76b900; }

table { width:100%; border-collapse: collapse; font-size: 13px; }
th { text-align:left; padding:7px 5px; color:#888; font-weight:500; font-size:11px; text-transform:uppercase; }
td { padding:7px 5px; border-top:1px solid #2a2a3e; font-variant-numeric: tabular-nums; }
.proc-cmd { font-family: "SF Mono", monospace; font-size:12px; color:#76b900; }
.proc-cpu { color:#ffb400; font-weight:600; }

.full-width { grid-column: 1 / -1; }
.thermal-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(100px,1fr)); gap:8px; }
.thermal-item { background:#1a1a2e; border-radius:8px; padding:9px; text-align:center; border:1px solid #2a2a3e; }
.thermal-temp { font-size:17px; font-weight:700; margin-top:4px; }
.thermal-zone { font-size:10px; color:#888; text-transform:uppercase; }
.temp-cool { color:#76b900; }
.temp-warm { color:#ffb400; }
.temp-hot { color:#ff5050; }

.docker-empty { color:#555; font-style:italic; padding:16px; text-align:center; }
.docker-item { display:flex; justify-content:space-between; align-items:center; padding:9px 11px; background:#1a1a2e; border-radius:8px; margin-bottom:7px; font-size:13px; }
.docker-name { color:#76b900; font-family:"SF Mono",monospace; }
.docker-status { color:#888; font-size:11px; }
.docker-image { color:#666; font-size:11px; font-family:"SF Mono",monospace; }

.refresh-time { color:#666; font-size:11px; text-align:center; margin-top:18px; }

/* 模型管理样式 */
.model-card { border-color: rgba(0,150,255,0.3); }
.model-item {
    display: flex; justify-content: space-between; align-items: center;
    padding: 12px 14px; background: #1a1a2e; border-radius: 10px;
    margin-bottom: 10px; border: 1px solid #2a2a3e;
    transition: border-color 0.3s;
}
.model-item.active { border-color: rgba(118,185,0,0.5); background: rgba(118,185,0,0.05); }
.model-item:hover { border-color: #444; }
.model-info { flex: 1; }
.model-name { font-size: 15px; font-weight: 600; color: #e0e0e0; }
.model-desc { font-size: 12px; color: #888; margin-top: 3px; }
.model-meta { font-size: 11px; color: #666; margin-top: 5px; font-family: "SF Mono", monospace; }
.model-actions { display: flex; gap: 8px; }
.btn {
    padding: 7px 14px; border-radius: 8px; border: none;
    font-size: 12px; font-weight: 600; cursor: pointer;
    transition: all 0.2s;
}
.btn-start { background: rgba(118,185,0,0.2); color: #76b900; }
.btn-start:hover { background: rgba(118,185,0,0.35); }
.btn-stop { background: rgba(255,80,80,0.15); color: #ff5050; }
.btn-stop:hover { background: rgba(255,80,80,0.3); }
.btn:disabled { opacity: 0.4; cursor: not-allowed; }
.status-dot {
    width: 8px; height: 8px; border-radius: 50%; display: inline-block;
    margin-right: 6px;
}
.status-dot.running { background: #76b900; box-shadow: 0 0 6px rgba(118,185,0,0.5); }
.status-dot.stopped { background: #555; }
</style>
</head>
<body>
<div class="container">
<header>
    <div>
        <h1><span class="icon">⚡</span> Spark 服务器监控 + 模型管理</h1>
        <div class="subtitle" id="host-info">NVIDIA DGX Spark</div>
    </div>
    <div><span class="badge badge-wait" id="badge">● 连接中</span></div>
</header>

<div class="grid">
    <!-- GPU 状态 -->
    <div class="card gpu-card full-width">
        <div class="card-title">🎮 GPU 状态</div>
        <div style="display:grid; grid-template-columns:repeat(auto-fit,minmax(130px,1fr)); gap:18px;">
            <div>
                <div class="metric" id="gpu-name">—</div>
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
                <div class="metric"><span id="gpu-mem-util">—</span><span class="metric-unit">%</span></div>
                <div class="metric-sub">显存利用率</div>
            </div>
            <div>
                <div class="metric"><span id="gpu-power">—</span><span class="metric-unit">W</span></div>
                <div class="metric-sub">功耗</div>
            </div>
            <div>
                <div class="metric" style="font-size:16px;" id="gpu-mem">— / —</div>
                <div class="metric-sub">显存使用</div>
            </div>
        </div>
    </div>

    <!-- 模型管理 -->
    <div class="card model-card full-width">
        <div class="card-title">🤖 模型管理</div>
        <div id="models-list">
            <div style="color:#555; padding:20px; text-align:center;">加载中...</div>
        </div>
    </div>

    <!-- CPU 负载 -->
    <div class="card">
        <div class="card-title">🖥️ CPU 负载</div>
        <div class="metric"><span id="load-1">—</span></div>
        <div class="metric-sub">1 / 5 / 15 分钟</div>
        <div class="bar"><div class="bar-fill" id="load-bar" style="width:0%"></div></div>
        <div class="metric-sub" id="uptime" style="margin-top:10px;">—</div>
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
        <div class="card-title">🌡️ CPU 温度（多热区）</div>
        <div class="thermal-grid" id="thermal-grid">
            <div class="thermal-item"><div class="thermal-zone">加载中...</div></div>
        </div>
    </div>

    <!-- Top 进程 -->
    <div class="card full-width">
        <div class="card-title">📊 进程 TOP 10（按 CPU）</div>
        <table>
            <thead><tr><th>PID</th><th>用户</th><th>CPU%</th><th>MEM%</th><th>命令</th></tr></thead>
            <tbody id="procs-tbody">
                <tr><td colspan="5" style="text-align:center;color:#555;padding:16px;">加载中...</td></tr>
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
    b.className = 'badge badge-' + (info.status==='ok'?'ok':info.status==='error'?'err':'wait');
    b.textContent = info.status==='ok'?'● 在线':info.status==='error'?'● 错误':'● 连接中';

    document.getElementById('host-info').textContent = 'NVIDIA DGX Spark · ' + (data.hostname||'—');

    const g = data.gpu||{};
    document.getElementById('gpu-name').textContent = g.name||'N/A';
    document.getElementById('gpu-idx').textContent = 'GPU ' + (g.index??0);
    document.getElementById('gpu-temp').textContent = intFmt(g.temp);
    document.getElementById('gpu-util').textContent = intFmt(g.util);
    document.getElementById('gpu-util-bar').style.width = (g.util||0)+'%';
    document.getElementById('gpu-util-bar').className = 'bar-fill '+barClass(g.util||0);
    // 用系统内存代替 GPU 显存（GB10 集成 GPU 共享系统内存）
    const sysMem = data.mem||{};
    if(sysMem.used!==undefined && sysMem.total!==undefined){
        const memUsedGB = (sysMem.used/1024).toFixed(1);
        const memTotalGB = (sysMem.total/1024).toFixed(1);
        document.getElementById('gpu-mem-util').textContent = intFmt(sysMem.percent);
        document.getElementById('gpu-mem').textContent = memUsedGB+' GB / '+memTotalGB+' GB';
    }else{
        document.getElementById('gpu-mem-util').textContent = intFmt(g.mem_util);
        document.getElementById('gpu-mem').textContent = (g.mem_used||'—')+' / '+(g.mem_total||'—');
    }
    document.getElementById('gpu-power').textContent = fmt(g.power,1);

    const l = data.load||[];
    document.getElementById('load-1').textContent = l.length>=3?`${fmt(l[0],2)} / ${fmt(l[1],2)} / ${fmt(l[2],2)}`:'—';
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
    }else{
        tb.innerHTML='<tr><td colspan="5" style="text-align:center;color:#555;padding:16px;">无数据</td></tr>';
    }

    const dl = document.getElementById('docker-list');
    if(data.docker&&data.docker.length){
        dl.innerHTML = data.docker.map(c=>`
            <div class="docker-item"><div><div class="docker-name">🐳 ${c.name}</div><div class="docker-image">${c.image}</div></div><div class="docker-status">${c.status}</div></div>
        `).join('');
    }else{
        dl.innerHTML='<div class="docker-empty">无运行容器</div>';
    }
}

function updateModels(models) {
    const list = document.getElementById('models-list');
    if(!models || !models.length) {
        list.innerHTML = '<div style="color:#555; padding:20px; text-align:center;">无可用模型</div>';
        return;
    }

    list.innerHTML = models.map(m => `
        <div class="model-item ${m.status==='running'?'active':''}" id="model-${m.id}">
            <div class="model-info">
                <div class="model-name">
                    <span class="status-dot ${m.status}"></span>
                    ${m.name}
                </div>
                <div class="model-desc">${m.description||''}</div>
                <div class="model-meta">端口: ${m.port} · 路径: ${m.model_path}</div>
            </div>
            <div class="model-actions">
                ${m.status==='stopped' ? `
                    <button class="btn btn-start" onclick="startModel('${m.id}')">启动</button>
                ` : ''}
                ${m.status==='running' ? `
                    <button class="btn btn-stop" onclick="stopModel('${m.id}')">停止</button>
                ` : ''}
            </div>
        </div>
    `).join('');
}

async function startModel(modelId) {
    if(!confirm('确认启动模型 ' + modelId + '？')) return;
    const btn = event.target;
    btn.disabled = true;
    btn.textContent = '启动中...';

    try {
        const resp = await fetch('/api/models/' + modelId + '/start', {method: 'POST'});
        const result = await resp.json();
        if(result.success) {
            alert('模型启动成功！');
            setTimeout(fetchModels, 2000);
        } else {
            alert('启动失败: ' + result.error);
            btn.disabled = false;
            btn.textContent = '启动';
        }
    } catch(e) {
        alert('请求失败: ' + e.message);
        btn.disabled = false;
        btn.textContent = '启动';
    }
}

async function stopModel(modelId) {
    if(!confirm('确认停止模型 ' + modelId + '？')) return;
    const btn = event.target;
    btn.disabled = true;
    btn.textContent = '停止中...';

    try {
        const resp = await fetch('/api/models/' + modelId + '/stop', {method: 'POST'});
        const result = await resp.json();
        if(result.success) {
            alert('模型已停止！');
            setTimeout(fetchModels, 2000);
        } else {
            alert('停止失败: ' + result.error);
            btn.disabled = false;
            btn.textContent = '停止';
        }
    } catch(e) {
        alert('请求失败: ' + e.message);
        btn.disabled = false;
        btn.textContent = '停止';
    }
}

async function fetchModels() {
    try {
        const resp = await fetch('/api/models');
        const data = await resp.json();
        updateModels(data.models || []);
    } catch(e) {
        console.error('Failed to fetch models:', e);
    }
}

function fetchData(){
    fetch('/api/status').then(r=>r.json()).then(info=>{
        updateSystemData(info.data||{}, info);
    }).catch(err=>{
        const b=document.getElementById('badge');
        b.className='badge badge-err'; b.textContent='● 连接失败';
    });
}

fetchData();
fetchModels();
setInterval(fetchData, 3000);
setInterval(fetchModels, 5000);
</script>
</body>
</html>
"""


class MonitorHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[HTTP] {self.address_string()} - {fmt % args}", flush=True)

    def _set_headers(self, content_type="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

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

        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path.startswith("/api/models/") and self.path.endswith("/start"):
            model_id = self.path.split("/")[3]
            result = start_model(model_id)
            self._set_headers()
            self.wfile.write(json.dumps(result).encode("utf-8"))

        elif self.path.startswith("/api/models/") and self.path.endswith("/stop"):
            model_id = self.path.split("/")[3]
            result = stop_model(model_id)
            self._set_headers()
            self.wfile.write(json.dumps(result).encode("utf-8"))

        else:
            self.send_response(404)
            self.end_headers()


def main():
    print("=" * 60, flush=True)
    print("  Spark 服务器监控 + 模型管理面板 (paramiko 版)", flush=True)
    print("=" * 60, flush=True)
    print(f"  采集间隔: {COLLECT_INTERVAL} 秒", flush=True)
    print(f"  HTTP 端口: {HTTP_PORT}", flush=True)
    print(f"  目标服务器: {SSH_HOST}:{SSH_PORT}", flush=True)
    print(f"  模型配置: {MODELS_CONFIG}", flush=True)
    print("=" * 60, flush=True)

    # 启动系统采集线程
    t1 = threading.Thread(target=collect_loop, daemon=True)
    t1.start()

    # 启动模型状态检查线程
    t2 = threading.Thread(target=model_status_loop, daemon=True)
    t2.start()

    # 启动 HTTP 服务
    server = http.server.HTTPServer(("0.0.0.0", HTTP_PORT), MonitorHandler)
    print(f"  ✅ 监控面板: http://localhost:{HTTP_PORT}/", flush=True)
    print(f"  按 Ctrl+C 停止", flush=True)
    print("=" * 60, flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[SHUTDOWN]", flush=True)


if __name__ == "__main__":
    main()
