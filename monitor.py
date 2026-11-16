#!/usr/bin/env python3
"""
Spark 服务器健康监控 + 模型管理 + LiteLLM 状态面板
- 后台线程每 3 秒通过 SSH（ssh_utils）采集系统状态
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
import shutil
import base64
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from ssh_utils import (
    SSH_HOST, SSH_PORT, SSH_USER, SSH_PASS,
    ssh_lock, ssh_state,
    SSH_MAX_RETRIES, SSH_BACKOFF_BASE, SSH_CIRCUIT_THRESHOLD, SSH_CIRCUIT_COOLDOWN,
    _reset_ssh, get_ssh_client, ssh_exec, set_alert_hook,
    host_exec, load_hosts_config, primary_host_id, list_hosts, reset_host_client,
    exec_on,
)

# ============ 多主机注册表 ============
HOSTS = load_hosts_config()
PRIMARY_HOST = primary_host_id()  # 主主机继续使用 ssh_exec（SPARK_SSH_* 凭据）


def get_host_cfg(host_id: str) -> dict:
    """获取主机配置，未找到时返回空 dict"""
    return next((h for h in HOSTS if h.get("id") == host_id), {})


def model_host(model: dict) -> str:
    """模型所属主机 id（旧配置无 host 字段时归属主主机）"""
    return model.get("host") or PRIMARY_HOST

# ============ 配置 ============
COLLECT_INTERVAL = 3
HTTP_PORT = int(os.environ.get("SPARK_HTTP_PORT", "8888"))
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# ============ 模型配置（读写收敛到 model_config 模块）============
import model_config  # noqa: E402 -- 共享 models.json 读写层（monitor 与 engine_switcher 共用）
from model_config import (  # noqa: E402
    _safe_json_loads,
    load_models_config,
)

# 模型配置文件路径由 model_config 解析；SPARK_MODELS_CONFIG 越界时忽略（限项目目录内）
SERVER_MODELS_DIR = os.environ.get("SPARK_MODELS_DIR", "/home/nvdspk01/models")


def save_models_config(models: list):
    """将模型列表写回 config/models.json（原子写入防损坏）。"""
    model_config.save_models_config(models, models_base_dir=SERVER_MODELS_DIR)
ALERT_WEBHOOK = os.environ.get("SPARK_ALERT_WEBHOOK", "")  # 健康告警 Webhook URL
LLAMA_SERVER_PATH = "/home/nvdspk01/llama.cpp/build/bin/llama-server"  # llama.cpp 服务路径

# ============ 全局状态 ============
cache = {
    "data": None,
    "hosts": {},   # 多主机采集结果 {host_id: parsed}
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

# 模型用量统计（复刻自 OpenRouter/new-api 类网关的用量分析）。
# LiteLLM 的用量端点（/spend/logs、/global/activity）只在配了 database_url 时
# 才有数据；没开时 enabled=False，前端降级为开启指引。
usage_state = {
    "enabled": False,
    "total": {"requests": 0, "tokens": 0, "spend": 0.0},
    "models": [],  # [{model, requests, tokens, spend}] 按请求数降序
    "last_update": 0,
}
usage_lock = threading.Lock()

start_lock = threading.Lock()  # 启动互斥锁（防止并发启动多模型导致 OOM）

# 告警状态追踪（避免重复发送）
alert_state = {
    "model_was_running": False,
    "last_alert_time": 0,
    "last_model_name": "",
}
ALERT_COOLDOWN = 300  # 告警冷却 5 分钟


# ============ 指标历史（趋势图数据源） ============
# 复刻自 Grafana / Datadog 类监控产品最核心的能力：实时值之外保留时间序列。
# 商业监控普遍把「历史保留」当收费档（Grafana Cloud 免费 14 天、Datadog 按指标按量），
# 本地工具一次性给足：默认 60 分钟，采样间隔与采集间隔一致（3s）。
HISTORY_MINUTES = int(os.environ.get("SPARK_HISTORY_MINUTES", "60"))
HISTORY_MAX_POINTS = 240  # /api/history 返回的最大点数（桶均降采样，控制响应体）
history = {}              # {host_id: deque[sample]} 每主机一条环形缓冲
history_lock = threading.Lock()  # 独立于 cache_lock：读趋势不堵采集


def _mem_to_mb(v):
    """把 '54123MiB'(nvidia) / '12.3GB'(amd) / 'N/A' 统一解析成 MB；解析不了返回 None"""
    if isinstance(v, (int, float)):
        return float(v)
    if not isinstance(v, str):
        return None
    m = re.match(r"^\s*([\d.]+)\s*([A-Za-z]*)\s*$", v)
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or "MB").upper()
    if unit.startswith("G"):
        return num * 1024
    if unit.startswith("K"):
        return num / 1024
    return num  # MiB / MB / 无单位按 MB


def _num_or_none(v):
    """数字原样返回；数字字符串解析后返回；其余 None（单次采样缺失不断线）"""
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return None
    return None


def _history_sample(parsed: dict) -> dict:
    """从一次采集结果提取趋势指标。无独显主机的 GPU 项给 None（图表不断线）"""
    gpu = (parsed.get("gpu") or {}) if isinstance(parsed, dict) else {}
    mem = (parsed.get("mem") or {}) if isinstance(parsed, dict) else {}
    load = (parsed.get("load") or []) if isinstance(parsed, dict) else []
    has_gpu = bool(gpu.get("name")) and gpu.get("name") != "N/A"
    used_mb = _mem_to_mb(gpu.get("mem_used")) if has_gpu else None
    total_mb = _mem_to_mb(gpu.get("mem_total")) if has_gpu else None
    return {
        "gpu_util": _num_or_none(gpu.get("util")) if has_gpu else None,
        "gpu_mem_pct": round(used_mb / total_mb * 100, 1) if used_mb is not None and total_mb else None,
        "gpu_temp": _num_or_none(gpu.get("temp")) if has_gpu else None,
        "mem_pct": _num_or_none(mem.get("percent")),
        "load1": _num_or_none(load[0]) if load else None,
    }


def _downsample(points: list, max_points: int = HISTORY_MAX_POINTS) -> list:
    """桶均降采样：点数超限时按时间分桶取均值，响应体恒定可控"""
    if len(points) <= max_points:
        return list(points)
    bucket = len(points) / max_points
    out = []
    for i in range(max_points):
        lo = int(i * bucket)
        hi = max(lo + 1, int((i + 1) * bucket))
        chunk = points[lo:hi]
        if not chunk:
            continue
        merged = {"t": chunk[-1].get("t")}
        for k in ("gpu_util", "gpu_mem_pct", "gpu_temp", "mem_pct", "load1"):
            vals = [p[k] for p in chunk if isinstance(p.get(k), (int, float))]
            merged[k] = round(sum(vals) / len(vals), 2) if vals else None
        out.append(merged)
    return out


def _record_history(hosts_data: dict):
    """把一轮采集结果写入每主机环形缓冲（采集线程调用；t 统一取本轮时间）"""
    sample_t = int(time.time())
    with history_lock:
        for hid, parsed in hosts_data.items():
            buf = history.get(hid)
            if buf is None:
                buf = deque(maxlen=max(2, HISTORY_MINUTES * 60 // max(1, COLLECT_INTERVAL)))
                history[hid] = buf
            sample = _history_sample(parsed)
            sample["t"] = sample_t
            buf.append(sample)


def _history_snapshot() -> dict:
    """趋势快照（/api/history 用）。先取 cache 副本再取 history，避免锁序嵌套"""
    with cache_lock:
        host_names = {hid: (d or {}).get("host_name") or hid for hid, d in (cache.get("hosts") or {}).items()}
    with history_lock:
        return {
            "interval": COLLECT_INTERVAL,
            "minutes": HISTORY_MINUTES,
            "hosts": {
                hid: {"name": host_names.get(hid, hid), "points": _downsample(list(buf))}
                for hid, buf in history.items()
            },
        }


def _build_slim_models(models: list) -> list:
    """裁剪模型列表供前端 API 使用（去除 stop_cmd，精简 backends）"""
    slim = []
    for m in models:
        sm = dict(m)
        if "backends" in sm:
            sm["backends"] = {
                bn: {"port": bc.get("port"), "container_name": bc.get("container_name", "")}
                for bn, bc in sm["backends"].items()
            }
        slim.append(sm)
    return slim


# ============ 工具函数 ============
def _handle_ssh_error(host_id: str, context: str):
    """根据主机类型选择正确的连接重置方式"""
    if host_id == PRIMARY_HOST:
        _reset_ssh(context)
    else:
        reset_host_client(host_id, context)


def _stop_all_backends(model: dict, host_id: str = None):
    """停止模型的所有后端（安全忽略异常）"""
    hid = host_id or model_host(model)
    for b_cfg in model.get("backends", {}).values():
        try:
            exec_on(hid, b_cfg.get("stop_cmd", "true"), timeout=10)
        except Exception:
            pass


def _parse_sections(text: str) -> dict:
    """解析 ===SECTION=== 分隔的文本块"""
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
    return sections


def _to_num(s, default=0):
    """从字符串中提取数字"""
    s = re.sub(r"[^\d.]", "", s)
    try:
        return float(s)
    except ValueError:
        return default


# ============ 模型配置加载 ============
def generate_model_config(sm: dict, next_port: int, host_id: str = None) -> dict:
    """为服务器发现的模型自动生成配置
    - nvidia 主机: 默认 vLLM 后端（非量化模型追加 SGLang）
    - amd / none 主机: 仅生成 llama.cpp 原生后端
    """
    host_id = host_id or PRIMARY_HOST
    host_cfg = get_host_cfg(host_id)
    gpu_vendor = host_cfg.get("gpu", "nvidia") if host_id != PRIMARY_HOST or host_cfg else "nvidia"
    models_dir = host_cfg.get("models_dir") or SERVER_MODELS_DIR
    llama_bin = host_cfg.get("llamacpp_path") or LLAMA_SERVER_PATH
    model_id = re.sub(r'[^a-z0-9-]', '-', sm["name"].lower()).strip('-')
    container_name = model_id
    # 判断模型类型
    name_lower = sm["name"].lower()
    path_lower = sm.get("path", "").lower()
    is_nvfp4 = "nvfp4" in name_lower or "nvfp4" in path_lower
    is_gguf = ".gguf" in name_lower or ".gguf" in path_lower
    gpu_mem = "0.55" if "27b" in name_lower else "0.45"

    backends = {}
    if gpu_vendor == "nvidia":
        backends["vllm"] = {
            "image": "vllm/vllm-openai:latest",
            "container_name": container_name,
            "port": next_port,
            "launch_cmd": (
                f"docker run -d --name {container_name} "
                f"--gpus all --network host -v {models_dir}:/models "
                f"vllm/vllm-openai:latest --model {sm['full_path']} "
                f"--host 0.0.0.0 --port {next_port} --trust-remote-code "
                f"--max-model-len 32768 --gpu-memory-utilization {gpu_mem}"
            ),
            "stop_cmd": f"docker stop -t 2 {container_name} 2>/dev/null; docker rm -f {container_name} 2>/dev/null; true",
            "status_cmd": (
                f"docker ps --filter name={container_name} --format '{{{{.Names}}}}' 2>/dev/null "
                f"| grep -q {container_name} && curl -s --max-time 3 "
                f"http://localhost:{next_port}/health 2>/dev/null | grep -q OK && echo running || echo stopped"
            ),
        }

        # 非 NVFP4/GGUF 模型自动添加 SGLang 后端
        if not is_nvfp4 and not is_gguf:
            sglang_port = next_port + 1
            sglang_container = f"{container_name}-sglang"
            backends["sglang"] = {
                "image": "lmsysorg/sglang:latest",
                "container_name": sglang_container,
                "port": sglang_port,
                "launch_cmd": (
                    f"docker run -d --name {sglang_container} "
                    f"--gpus all -p {sglang_port}:8000 -v {models_dir}:/models "
                    f"lmsysorg/sglang:latest python3 -m sglang.launch_server "
                    f"--model-path {sm['full_path']} --host 0.0.0.0 --port 8000 "
                    f"--trust-remote-code --context-length 32768 --mem-fraction-static 0.70"
                ),
                "stop_cmd": f"docker stop -t 2 {sglang_container} 2>/dev/null; docker rm -f {sglang_container} 2>/dev/null; true",
                "status_cmd": (
                    f"docker ps --filter name={sglang_container} --format '{{{{.Names}}}}' 2>/dev/null "
                    f"| grep -q {sglang_container} && [ $(curl -s -o /dev/null -w '%{{http_code}}' --max-time 3 "
                    f"http://localhost:{sglang_port}/health 2>/dev/null) = 200 ] && echo running || echo stopped"
                ),
            }

    # GGUF 模型 或 非 nvidia 主机: 生成 llama.cpp 后端
    if is_gguf or not backends:
        llama_port = next_port + 100  # llama.cpp 用偏移端口
        gguf_path = sm["full_path"] if is_gguf else f"{models_dir}/{sm['path']}"
        backends["llamacpp"] = {
            "port": llama_port,
            "launch_cmd": (
                f"{llama_bin} --model {gguf_path} "
                f"--host 0.0.0.0 --port {llama_port} "
                f"--n-gpu-layers 99 --ctx-size 8192"
            ),
            "stop_cmd": f"pkill -f 'llama-server.*--port {llama_port}' 2>/dev/null; true",
            "status_cmd": f"curl -s --max-time 3 http://localhost:{llama_port}/health 2>/dev/null | grep -q ok && echo running || echo stopped",
        }
        if not is_gguf:
            # 非 nvidia 主机的非 GGUF 模型（ safetensors 等）需转换，先标记不兼容
            backends["llamacpp"]["note"] = "非 GGUF 模型需先转换为 GGUF 格式"

    cfg = {
        "id": model_id,
        "name": sm["name"],
        "description": f"自动发现 · {sm.get('model_type', '')} · {sm.get('size', '?')}",
        "model_path": sm["full_path"],
        "huggingface_repo": "",
        "host": host_id,
        "default_backend": "llamacpp" if is_gguf else next(iter(backends), "vllm"),
        "backends": backends,
    }
    if is_nvfp4:
        cfg["incompatible_backends"] = {"sglang": "NVFP4 量化格式与 SGLang 不兼容", "llamacpp": "NVFP4 需转为 GGUF 格式"}
    elif gpu_vendor != "nvidia":
        cfg["incompatible_backends"] = {"vllm": "AMD 主机不支持 CUDA 版 vLLM", "sglang": "AMD 主机不支持 CUDA 版 SGLang"}

    return cfg


# ============ 服务器模型实时发现 ============
MODEL_SCAN_CMD = r"""bash -c '
echo "===DOCKER==="
docker ps --format "{{{{.Names}}}}|{{{{.Image}}}}|{{{{.Status}}}}|{{{{.Ports}}}}" 2>/dev/null
echo "===MODELS_DIR==="
BASE="{models_dir}"
find "$BASE" -maxdepth 3 -name "config.json" -type f 2>/dev/null | while read cfg; do
    dir=$(dirname "$cfg")
    rel="${{dir#$BASE/}}"
    size=$(du -sh "$dir" 2>/dev/null | cut -f1)
    # 尝试从 config.json 提取模型类型
    mtype=$(cat "$cfg" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d.get(chr(109)+chr(111)+chr(100)+chr(101)+chr(108)+chr(95)+chr(116)+chr(121)+chr(112)+chr(101),str()))" 2>/dev/null || echo "")
    echo "$rel|$size|$mtype"
done
# 扫描 GGUF 文件（llama.cpp 格式，跳过非首分片）
find "$BASE" -maxdepth 3 -name "*.gguf" -type f 2>/dev/null | while read gf; do
    fname=$(basename "$gf")
    # 跳过非首分片（如 -00002-of-00004.gguf）
    case "$fname" in *-of-*) case "$fname" in *-00001-of-*) ;; *) continue;; esac;; esac
    rel="${{gf#$BASE/}}"
    # 分片模型计算目录总大小
    case "$fname" in *-00001-of-*) size=$(du -sh "$(dirname "$gf")" 2>/dev/null | cut -f1);; *) size=$(du -sh "$gf" 2>/dev/null | cut -f1);; esac
    echo "$rel|$size|gguf"
done
echo "===API_CHECK==="
for port in 8000 8001 8002 8003 8004 8005 8006 8010 8011 8012 8013 8014 8015 8080 8081 8082 8083 8084 8085 8090 8091 8092 8110 8111 8112 8113 8114 8115 8200 8201 8202 9000 9001 9010; do
    resp=$(curl -s -m 2 http://localhost:$port/v1/models 2>/dev/null)
    if echo "$resp" | grep -q '"id"'; then
        echo "PORT=$port RESP=$resp"
    fi
done
echo "===LLAMA_PROC==="
ps aux | grep -E "llama-server|ds4-server" | grep -v grep | head -5
echo "===MEM==="
free -g | awk "/^Mem:/{{print \$2,\$7}}"
echo "===END==="
'"""


def build_scan_cmd(models_dir: str) -> str:
    return MODEL_SCAN_CMD.format(models_dir=models_dir)


def scan_server_models(host_id: str = None, models_dir: str = None):
    """通过SSH扫描服务器上的模型目录、Docker容器和API端点，一次性批量获取。
    host_id 为空时使用主主机。"""
    host_id = host_id or PRIMARY_HOST
    if not models_dir:
        models_dir = get_host_cfg(host_id).get("models_dir") or SERVER_MODELS_DIR
    raw = exec_on(host_id, build_scan_cmd(models_dir), timeout=20)

    sections = _parse_sections(raw)

    # 解析内存信息
    mem_info = {"total_gb": 0, "avail_gb": 0}
    if "MEM" in sections:
        parts = sections["MEM"].split()
        if len(parts) == 2:
            try:
                mem_info = {"total_gb": int(parts[0]), "avail_gb": int(parts[1])}
            except ValueError:
                pass

    # 解析 Docker 容器
    containers = []
    if "DOCKER" in sections:
        for line in sections["DOCKER"].splitlines():
            line = line.strip()
            if not line or "|" not in line:
                continue
            parts = line.split("|")
            if len(parts) >= 4:
                containers.append({
                    "name": parts[0],
                    "image": parts[1],
                    "status": parts[2],
                    "ports": parts[3],
                })

    # 解析服务器模型目录
    server_models = []
    if "MODELS_DIR" in sections:
        for line in sections["MODELS_DIR"].splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split("|", 2)
            rel_path = parts[0]
            size = parts[1] if len(parts) > 1 else "?"
            mtype = parts[2].strip() if len(parts) > 2 else ""
            server_models.append({
                "path": rel_path,
                "full_path": f"/models/{rel_path}",
                "size": size,
                "model_type": mtype,
                "name": os.path.basename(rel_path),
            })

    # 解析 API 检查结果
    running_apis = []
    if "API_CHECK" in sections:
        for line in sections["API_CHECK"].splitlines():
            line = line.strip()
            if not line or not line.startswith("PORT="):
                continue
            port_match = re.match(r"^PORT=(\d+)\s+RESP=(.*)$", line)
            if port_match:
                port = port_match.group(1)
                resp_str = port_match.group(2)
                resp_data = _safe_json_loads(resp_str, {})
                for m in resp_data.get("data", []):
                    running_apis.append({
                        "port": port,
                        "model_id": m.get("id", "?"),
                    })

    # 解析 llama-server / ds4-server 进程
    llama_procs = []
    if "LLAMA_PROC" in sections:
        for line in sections["LLAMA_PROC"].splitlines():
            line = line.strip()
            if not line:
                continue
            if "llama-server" in line or "ds4-server" in line:
                # 提取端口号
                port_m = re.search(r'--port\s+(\d+)', line)
                model_m = re.search(r'(?:--model|-m)\s+(\S+)', line)
                llama_procs.append({
                    "port": port_m.group(1) if port_m else "8080",
                    "model": model_m.group(1) if model_m else "",
                    "cmdline": line,
                })

    return containers, server_models, running_apis, llama_procs, mem_info


# ============ 系统数据采集 ============
# GPU 采集段按主机 gpu 类型生成（nvidia: nvidia-smi / amd: rocm-smi / none: 无独显）
_GPU_NVIDIA = r'''
echo "===GPU==="
nvidia-smi --query-gpu=index,name,temperature.gpu,utilization.gpu,utilization.memory,memory.used,memory.total,power.draw --format=csv,noheader 2>/dev/null
echo "===GPU_PROC==="
nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader 2>/dev/null || echo "none"'''

_GPU_AMD = r'''
echo "===GPU_JSON==="
rocm-smi --showproductname --showtemp --showuse --showmemuse --showmeminfo vram --json 2>/dev/null
echo "===GPU_PROC==="
rocm-smi --showpids --json 2>/dev/null || echo "none"'''

_GPU_NONE = '''
echo "===GPU_PROC==="
echo "none"'''


def build_collect_cmd(gpu_vendor: str) -> str:
    gpu_section = {"nvidia": _GPU_NVIDIA, "amd": _GPU_AMD}.get(gpu_vendor, _GPU_NONE)
    return r"""bash -c '
echo "===HOSTNAME==="
hostname
echo "===UPTIME==="
uptime
echo "===LOAD==="
cat /proc/loadavg
echo "===MEM==="
free -m
echo "===DISK==="
df -h / | tail -1""" + gpu_section + r'''
echo "===THERMAL==="
for z in /sys/class/thermal/thermal_zone*/temp; do echo "$z $(cat $z 2>/dev/null)"; done | head -4
echo "===TOP==="
ps -eo pid,user,pcpu,pmem,comm --sort=-pcpu | head -6
echo "===DOCKER==="
docker ps --format "{{.Names}}|{{.Status}}|{{.Image}}" 2>/dev/null
echo "===LLAMA_PROC==="
ps aux | grep -E "llama-server|ds4-server" | grep -v grep | head -5
echo "===END==="
'
'''


def parse_gpu_amd(sections: dict, result: dict):
    """解析 rocm-smi JSON 输出，填充与 nvidia 相同结构的 gpu / gpu_procs"""
    gpu = {"index": 0, "name": "AMD GPU", "temp": 0, "util": 0, "mem_util": 0,
           "mem_used": "N/A", "mem_total": "N/A", "power": 0}
    data = _safe_json_loads(sections.get("GPU_JSON", "{}"), {})
    for key, card in data.items():
        if not isinstance(card, dict):
            continue
        gpu["name"] = card.get("Product Name", card.get("GPU Product Name", key)) or key
        for ck, cv in card.items():
            lk = ck.lower()
            if "temperature" in lk and "edge" in lk:
                gpu["temp"] = _to_num(str(cv))
            elif lk.startswith("gpu use"):
                gpu["util"] = _to_num(str(cv))
            elif "memory activity" in lk:
                gpu["mem_util"] = _to_num(str(cv))
            elif "vram used memory" in lk:
                gpu["mem_used"] = f"{_to_num(str(cv)) / 1024 ** 3:.1f}GB"
            elif "vram total memory" in lk:
                gpu["mem_total"] = f"{_to_num(str(cv)) / 1024 ** 3:.1f}GB"
        break  # 仅取第一张卡
    result["gpu"] = gpu

    # AMD GPU 进程（ROCm 版本差异大，解析失败则留空）
    pids_data = _safe_json_loads(sections.get("GPU_PROC", "{}"), {})
    for p in pids_data.get("pids", []):
        if isinstance(p, dict) and p.get("pid"):
            result["gpu_procs"].append({
                "pid": str(p.get("pid")),
                "name": str(p.get("name") or p.get("process", "?")),
                "mem": str(p.get("memory", "?")),
            })


def _parse_mem_section(text: str) -> dict:
    """解析 MEM section"""
    for line in text.splitlines():
        if line.startswith("Mem:"):
            cols = line.split()
            if len(cols) >= 7:
                return {
                    "total": int(cols[1]), "used": int(cols[2]),
                    "free": int(cols[3]), "avail": int(cols[6]),
                    "percent": round(int(cols[2]) / int(cols[1]) * 100, 1) if int(cols[1]) > 0 else 0,
                }
    return {"total": 0, "used": 0, "free": 0, "avail": 0, "percent": 0}


def _parse_disk_section(text: str) -> dict:
    """解析 DISK section"""
    cols = text.split()
    if len(cols) >= 5:
        pct = 0
        try:
            pct = int(cols[4].rstrip("%"))
        except ValueError:
            pass
        return {"total": cols[1], "used": cols[2], "avail": cols[3], "percent": pct}
    return {"total": "0", "used": "0", "avail": "0", "percent": 0}


def _parse_gpu_nvidia(text: str) -> dict:
    """解析 GPU section (nvidia-smi CSV 格式)"""
    parts = [p.strip() for p in text.strip().split(",")]
    if len(parts) < 5:
        return {}
    mem_used = parts[5] if len(parts) > 5 and parts[5] != '[N/A]' else '共享'
    mem_total = parts[6] if len(parts) > 6 and parts[6] != '[N/A]' else '共享'
    return {
        "index": int(parts[0]) if parts[0].isdigit() else 0,
        "name": parts[1],
        "temp": _to_num(parts[2]) if len(parts) > 2 else 0,
        "util": _to_num(parts[3]) if len(parts) > 3 else 0,
        "mem_util": _to_num(parts[4]) if len(parts) > 4 else 0,
        "mem_used": mem_used, "mem_total": mem_total,
        "power": _to_num(parts[7]) if len(parts) > 7 else 0,
    }


def _parse_thermal_section(text: str) -> list:
    """解析 THERMAL section"""
    result = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 2:
            try:
                temp_c = int(parts[1]) / 1000
                zone = parts[0].split("/")[-2] if "/" in parts[0] else parts[0]
                result.append({"zone": zone, "temp": round(temp_c, 1)})
            except (ValueError, IndexError):
                pass
    return result


def _parse_top_section(text: str) -> list:
    """解析 TOP section"""
    result = []
    for line in text.splitlines()[1:]:
        cols = line.split()
        if len(cols) >= 5:
            try:
                result.append({
                    "pid": cols[0], "user": cols[1],
                    "cpu": float(cols[2]), "mem": float(cols[3]),
                    "cmd": " ".join(cols[4:]),
                })
            except (ValueError, IndexError):
                pass
    return result


def _parse_docker_section(text: str) -> list:
    """解析 DOCKER section"""
    result = []
    for line in text.splitlines():
        line = line.strip()
        if not line or "|" not in line:
            continue
        parts = line.split("|")
        if len(parts) >= 3:
            result.append({"name": parts[0], "status": parts[1], "image": parts[2]})
    return result


def _parse_native_procs(text: str) -> list:
    """解析 LLAMA_PROC section (llama-server / ds4-server 进程)"""
    result = []
    for line in text.splitlines():
        line = line.strip()
        if not line or "bash -c" in line or "grep" in line:
            continue
        if "llama-server" in line:
            port_m = re.search(r'--port\s+(\d+)', line)
            model_m = re.search(r'--model\s+(\S+)', line)
            ctx_m = re.search(r'--ctx-size\s+(\d+)', line)
            result.append({
                "name": "llama-server",
                "port": port_m.group(1) if port_m else "8080",
                "model": os.path.basename(model_m.group(1)) if model_m else "",
                "ctx": ctx_m.group(1) if ctx_m else "",
            })
        elif "ds4-server" in line:
            port_m = re.search(r'--port\s+(\d+)', line)
            model_m = re.search(r'(?:-m|--model)\s+(\S+)', line)
            ctx_m = re.search(r'--ctx\s+(\d+)', line)
            result.append({
                "name": "ds4-server",
                "port": port_m.group(1) if port_m else "8000",
                "model": os.path.basename(model_m.group(1)) if model_m else "",
                "ctx": ctx_m.group(1) if ctx_m else "",
            })
    return result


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
        "native_procs": [],
    }

    sections = _parse_sections(text)

    if "HOSTNAME" in sections:
        result["hostname"] = sections["HOSTNAME"].strip()

    if "UPTIME" in sections:
        result["uptime"] = sections["UPTIME"].strip()

    if "LOAD" in sections:
        parts = sections["LOAD"].split()
        result["load"] = [float(p) for p in parts[:3] if re.match(r"^[\d.]+$", p)]

    if "MEM" in sections:
        result["mem"] = _parse_mem_section(sections["MEM"])

    if "DISK" in sections:
        result["disk"] = _parse_disk_section(sections["DISK"])

    if "GPU" in sections:
        gpu_data = _parse_gpu_nvidia(sections["GPU"])
        if gpu_data:
            result["gpu"] = gpu_data

    # AMD 主机：rocm-smi JSON 输出（覆盖默认 GPU 信息）
    if "GPU_JSON" in sections:
        parse_gpu_amd(sections, result)

    if "GPU_PROC" in sections:
        for line in sections["GPU_PROC"].splitlines():
            line = line.strip()
            if not line or line == "none":
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3:
                result["gpu_procs"].append({"pid": parts[0], "name": parts[1], "mem": parts[2]})

    if "THERMAL" in sections:
        result["thermal"] = _parse_thermal_section(sections["THERMAL"])

    if "TOP" in sections:
        result["top_procs"] = _parse_top_section(sections["TOP"])

    if "DOCKER" in sections:
        result["docker"] = _parse_docker_section(sections["DOCKER"])

    if "LLAMA_PROC" in sections:
        result["native_procs"] = _parse_native_procs(sections["LLAMA_PROC"])

    return result


def _collect_host(h: dict) -> dict:
    """采集单台主机数据（供线程池调用）"""
    hid = h["id"]
    try:
        raw = exec_on(hid, build_collect_cmd(h.get("gpu", "none")), timeout=10)
        parsed = parse_raw(raw)
        parsed["id"] = hid
        parsed["host"] = hid
        parsed["host_name"] = h.get("name", hid)
        parsed["gpu_vendor"] = h.get("gpu", "none")
        parsed["is_primary"] = hid == PRIMARY_HOST
        return parsed
    except Exception as e:
        print(f"[COLLECT] {hid} ERROR: {e}", flush=True)
        _handle_ssh_error(hid, "collect_loop 异常")
        return {
            "id": hid,
            "host": hid, "host_name": h.get("name", hid),
            "status": "error", "error": str(e)[:200],
        }


def collect_loop():
    """系统数据采集线程 — 并行遍历所有启用的主机采集"""
    while True:
        enabled_hosts = [h for h in HOSTS if h.get("enabled")]
        hosts_data = {}

        if len(enabled_hosts) <= 1:
            for h in enabled_hosts:
                hosts_data[h["id"]] = _collect_host(h)
        else:
            with ThreadPoolExecutor(max_workers=len(enabled_hosts)) as pool:
                futures = {pool.submit(_collect_host, h): h["id"] for h in enabled_hosts}
                for fut in as_completed(futures):
                    hosts_data[futures[fut]] = fut.result()

        primary_data = hosts_data.get(PRIMARY_HOST) or next(iter(hosts_data.values()), None)
        ok_count = sum(1 for d in hosts_data.values() if d.get("status") != "error")

        with cache_lock:
            cache["hosts"] = hosts_data
            cache["data"] = primary_data
            cache["status"] = "ok" if primary_data and primary_data.get("status") != "error" else "error"
            cache["last_collect_at"] = time.time()
            cache["collect_count"] += 1
            cache["fail_count"] += len(hosts_data) - ok_count
            cache["last_error"] = ""

        _record_history(hosts_data)

        time.sleep(COLLECT_INTERVAL)


# ============ 健康告警 ============
def send_alert(message: str):
    """发送 Webhook 告警（支持企业微信/钉钉/Slack 格式）"""
    if not ALERT_WEBHOOK:
        return
    now = time.time()
    if now - alert_state["last_alert_time"] < ALERT_COOLDOWN:
        return
    alert_state["last_alert_time"] = now
    try:
        # 仅允许 https webhook，防 SSRF（企业微信/钉钉/Slack 均为 https）
        if not ALERT_WEBHOOK.startswith("https://"):
            print("[ALERT] 已跳过非 https 的 webhook 配置", flush=True)
            return
        # 通用 JSON 格式（兼容企业微信/钉钉/Slack）
        payload = json.dumps({
            "msgtype": "text",
            "text": {"content": f"⚠️ Spark 监控告警\n{message}\n时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"},
        }).encode("utf-8")
        req = urllib.request.Request(
            ALERT_WEBHOOK,
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=10)
        print(f"[ALERT] 已发送: {message}", flush=True)
    except Exception as e:
        print(f"[ALERT] 发送失败: {e}", flush=True)


# SSH 熔断等严重事件通过共享模块的告警钩子上报
set_alert_hook(send_alert)


def check_model_alert(active_model, models):
    """检测模型掉线并告警"""
    is_running = active_model is not None
    was_running = alert_state["model_was_running"]

    if was_running and not is_running:
        send_alert(f"模型掉线: {alert_state.get('last_model_name', '未知模型')} 已停止运行")

    # 记录当前运行模型名称
    if is_running:
        for m in models:
            if m.get("status") == "running":
                alert_state["last_model_name"] = m.get("name", m.get("id", ""))
                break

    alert_state["model_was_running"] = is_running


# ============ 内存自动保护 ============
MEM_CRITICAL_GB = 3   # 可用内存低于此值 → 自动停止所有模型
MEM_WARNING_GB = 6    # 可用内存低于此值 → 发送告警
mem_protect_state = {"last_action_time": 0, "last_warning_time": 0}


def check_memory_protection(mem_info: dict, running_models: list, host_id: str = None):
    """检查内存，危急时自动停止模型防止 OOM 死机（按主机路由停止命令）"""
    avail_gb = mem_info.get("avail_gb", 0)
    total_gb = mem_info.get("total_gb", 0)
    if not avail_gb:
        return

    now = time.time()

    # 危急：自动停止所有运行中模型
    if avail_gb < MEM_CRITICAL_GB and running_models:
        if now - mem_protect_state["last_action_time"] > 60:
            mem_protect_state["last_action_time"] = now
            names = [m.get("id", "?") for m in running_models]
            print(f"[MEM-PROTECT] ⚠️ {host_id or PRIMARY_HOST} 可用内存仅 {avail_gb}GB < {MEM_CRITICAL_GB}GB，自动停止: {names}", flush=True)
            for m in running_models:
                _stop_all_backends(m, host_id)
            send_alert(f"内存危急（{host_id or PRIMARY_HOST}）！可用仅 {avail_gb}GB，已自动停止所有模型")

    # 警告
    elif avail_gb < MEM_WARNING_GB and running_models:
        if now - mem_protect_state["last_warning_time"] > 300:
            mem_protect_state["last_warning_time"] = now
            print(f"[MEM-PROTECT] ⚠️ 内存偏低: {avail_gb}GB / {total_gb}GB", flush=True)
            send_alert(f"内存偏低: 可用 {avail_gb}GB / 总 {total_gb}GB")


# ============ LiteLLM 自动联动 ============
def _find_litellm_cmd() -> str:
    """动态查找 litellm 可执行路径，兼容多环境部署"""
    litellm_bin = ssh_exec(
        "for p in /home/nvdspk01/.litellm-venv/bin/litellm "
        "$(which litellm 2>/dev/null) "
        "$(find /home -name litellm -path '*/bin/litellm' -executable 2>/dev/null | head -3); do "
        "[ -x \"$p\" ] && echo \"$p\" && break; done",
        timeout=10
    ).strip()
    if litellm_bin:
        return litellm_bin
    return "python3 -m litellm"


def _restart_litellm_process():
    """pkill 旧进程 + nohup 启动新进程（供 sync 和手动重启共用）"""
    ssh_exec("pkill -f 'litellm --config' 2>/dev/null; sleep 2", timeout=10)
    start_cmd = _find_litellm_cmd()
    ssh_exec(
        f"nohup {start_cmd} --config /tmp/litellm_config.yaml "
        "--port 4000 --host 0.0.0.0 > /tmp/litellm.log 2>&1 &",
        timeout=10
    )


def sync_litellm_config(active_model_id, models):
    """当模型运行状态变化时，自动更新 LiteLLM 配置并重启"""
    if not active_model_id:
        return
    model = next((m for m in models if m.get("id") == active_model_id), None)
    if not model:
        return
    backend = model.get("active_backend")
    if not backend:
        return
    backends = model.get("backends", {})
    b_cfg = backends.get(backend, {})
    port = b_cfg.get("port")
    if not port:
        return

    model_path = model.get("model_path", "")
    # 生成 LiteLLM 配置（api_key 从环境变量读取，本地推理网关默认留空）
    litellm_api_key = os.environ.get("SPARK_LITELLM_API_KEY", "")
    track_usage = os.environ.get("SPARK_LITELLM_TRACK_USAGE", "").lower() in ("1", "true", "yes")
    db_line = (
        "\ngeneral_settings:\n  database_url: sqlite:////tmp/litellm_usage.db\n"
        if track_usage
        else ""
    )
    litellm_cfg = f"""model_list:
  - model_name: default
    litellm_params:
      model: openai/{model_path}
      api_base: http://127.0.0.1:{port}/v1
      api_key: "{litellm_api_key}"
""" + db_line
    try:
        # 检查配置是否已一致
        existing = ssh_exec("cat /tmp/litellm_config.yaml 2>/dev/null", timeout=5)
        if f"http://127.0.0.1:{port}/v1" in existing:
            return  # 已一致，无需更新

        # 写入新配置
        safe_cfg = litellm_cfg.replace("'", "'\\''")
        ssh_exec(f"printf '%s' '{safe_cfg}' > /tmp/litellm_config.yaml", timeout=5)
        print(f"[LITELLM] 配置已更新 -> port {port}", flush=True)

        # 重启 LiteLLM
        _restart_litellm_process()
        print(f"[LITELLM] 已重启，指向 {model_path} (port {port})", flush=True)
    except Exception as e:
        print(f"[LITELLM] 同步失败: {e}", flush=True)


# ============ 模型管理 ============
def _auto_remove_missing(config_models, server_paths, host_models_dir):
    """自动删除配置中有但服务器上不存在的模型（仅管理目录内）"""
    def _in_managed_dir(path):
        return path.startswith("/models/") or path.startswith(host_models_dir)
    removed = [m for m in config_models if _in_managed_dir(m.get("model_path", "")) and m.get("model_path", "") not in server_paths]
    if not removed:
        return config_models, False
    result = [m for m in config_models if m.get("model_path", "") in server_paths]
    for rm in removed:
        print(f"[CONFIG] 自动移除不存在的模型: {rm['id']} ({rm.get('model_path','')})", flush=True)
    return result, True


def _auto_add_discovered(config_models, server_models, config_paths, hid):
    """自动添加服务器上有但配置中没有的模型"""
    used_ports = set()
    for m in config_models:
        for b_cfg in m.get("backends", {}).values():
            if b_cfg.get("port"):
                used_ports.add(b_cfg["port"])
    next_port = 8010
    changed = False

    for sm in server_models:
        if sm["full_path"] not in config_paths:
            while next_port in used_ports:
                next_port += 1
            new_cfg = generate_model_config(sm, next_port, host_id=hid)
            config_models.append(new_cfg)
            config_paths[sm["full_path"]] = new_cfg
            used_ports.add(next_port)
            next_port += 1
            print(f"[CONFIG] {hid} 自动添加发现的模型: {new_cfg['id']} (port {next(iter(new_cfg['backends'].values()))['port']})", flush=True)
            changed = True

    # 自动更新已配置模型的容量/类型信息
    for sm in server_models:
        cfg_model = config_paths.get(sm["full_path"])
        if cfg_model and sm.get("size"):
            new_desc = f"自动发现 · {sm.get('model_type', '')} · {sm['size']}"
            if cfg_model.get("description", "") != new_desc and "自动发现" in cfg_model.get("description", ""):
                cfg_model["description"] = new_desc
                changed = True

    return config_models, config_paths, changed


def _detect_backend_status(model, containers, running_apis, llama_procs):
    """检测单个模型所有后端的运行状态，返回 (backend_statuses, backend_loading, status, active_backend)"""
    backends = model.get("backends", {})
    backend_statuses = {}
    backend_loading = {}

    for b_name, b_cfg in backends.items():
        container = b_cfg.get("container_name", "")
        port = b_cfg.get("port")
        if not port:
            backend_statuses[b_name] = False
            backend_loading[b_name] = False
            continue

        if b_name in ("llamacpp", "ds4"):
            proc_running = any(p["port"] == str(port) for p in llama_procs)
            api_ok = any(r["port"] == str(port) for r in running_apis)
            backend_statuses[b_name] = proc_running and api_ok
            backend_loading[b_name] = proc_running and not api_ok
        else:
            container_running = any(c["name"] == container for c in containers)
            api_ok = False
            if container_running:
                api_ok = any(r["port"] == str(port) for r in running_apis)
            backend_statuses[b_name] = container_running and api_ok
            backend_loading[b_name] = container_running and not api_ok

    any_running = any(backend_statuses.values())
    any_loading = any(backend_loading.values())
    running_backend = next((b for b, s in backend_statuses.items() if s), None)
    loading_backend = next((b for b, s in backend_loading.items() if s), None)

    if any_running:
        status = "running"
    elif any_loading:
        status = "loading"
    else:
        status = "stopped"

    return backend_statuses, backend_loading, status, running_backend or loading_backend


def _build_discovered_models(server_models, config_paths, running_apis, hid):
    """构建未配置但在服务器上发现的模型列表"""
    discovered_list = []
    active = None
    for sm in server_models:
        if sm["full_path"] not in config_paths:
            matching_api = next(
                (r for r in running_apis
                 if r["model_id"] == sm["name"] or sm["name"] in r["model_id"]
                 or sm["path"] in r["model_id"]),
                None
            )
            is_running = matching_api is not None
            discovered = {
                "id": f"discovered-{hid}-{sm['name']}",
                "name": sm["name"],
                "description": f"服务器发现的模型 · {sm['model_type']}" if sm["model_type"] else "服务器发现的模型（未配置启动参数）",
                "model_path": sm["full_path"],
                "host": hid,
                "size": sm["size"],
                "model_type": sm["model_type"],
                "configured": False,
                "exists_on_server": True,
                "status": "running" if is_running else "available",
                "backends": {},
                "backend_statuses": {},
                "active_backend": f"port:{matching_api['port']}" if matching_api else None,
            }
            discovered_list.append(discovered)
            if is_running and active is None:
                active = discovered["id"]
    return discovered_list, active


def _refresh_host_models(hid: str):
    """刷新一台主机上的模型状态：扫描 + 自动增删配置 + 状态检测
    返回 (updated_models, active_model_id, mem_info)"""
    full_config = load_models_config()
    config_models = [m for m in full_config if model_host(m) == hid]
    host_models_dir = get_host_cfg(hid).get("models_dir") or SERVER_MODELS_DIR

    containers, server_models, running_apis, llama_procs, mem_info = scan_server_models(hid)

    config_paths = {m.get("model_path", ""): m for m in config_models}
    server_paths = {s["full_path"] for s in server_models}

    # 自动删除不存在的模型
    if server_models or containers:
        config_models, removed = _auto_remove_missing(config_models, server_paths, host_models_dir)
        if removed:
            config_paths = {m.get("model_path", ""): m for m in config_models}
            config_changed = True
        else:
            config_changed = False
    else:
        config_changed = False

    # 自动添加发现的模型
    config_models, config_paths, added = _auto_add_discovered(config_models, server_models, config_paths, hid)
    config_changed = config_changed or added

    # 写回配置文件
    if config_changed:
        other = [m for m in full_config if model_host(m) != hid]
        save_models_config(other + config_models)

    updated_models = []
    active = None

    # 处理已配置的模型
    for model in config_models:
        model_path = model.get("model_path", "")
        server_info = next((s for s in server_models if s["full_path"] == model_path), None)
        backends = model.get("backends", {})

        backend_statuses, backend_loading, status, active_backend = _detect_backend_status(
            model, containers, running_apis, llama_procs
        )

        model_status = {
            "id": model["id"],
            "name": model.get("name", model["id"]),
            "description": model.get("description", ""),
            "model_path": model_path,
            "host": model_host(model),
            "default_backend": model.get("default_backend", "vllm"),
            "incompatible_backends": model.get("incompatible_backends"),
            "status": status,
            "active_backend": active_backend,
            "backend_statuses": backend_statuses,
            "backend_loading": backend_loading,
            "configured": True,
            "size": server_info["size"] if server_info else "?",
            "model_type": server_info["model_type"] if server_info else "",
            "exists_on_server": server_info is not None,
            "backends": {bn: {"port": bc.get("port"), "container_name": bc.get("container_name", ""), "stop_cmd": bc.get("stop_cmd", "")} for bn, bc in backends.items()},
        }
        updated_models.append(model_status)

        if status in ("running", "loading") and active is None:
            active = model["id"]

    # 添加未配置的发现模型
    disc_models, disc_active = _build_discovered_models(server_models, config_paths, running_apis, hid)
    updated_models.extend(disc_models)
    if disc_active and active is None:
        active = disc_active

    return updated_models, active, mem_info


def model_status_loop():
    """定期检查模型运行状态 — 遍历启用的主机，实时发现模型并合并配置"""
    while True:
        all_models = []
        active = None
        primary_mem = {}
        try:
            for h in [x for x in HOSTS if x.get("enabled")]:
                hid = h["id"]
                try:
                    host_models, host_active, mem_info = _refresh_host_models(hid)
                    all_models.extend(host_models)
                    if host_active and active is None:
                        active = host_active
                    if hid == PRIMARY_HOST:
                        primary_mem = mem_info

                    # 每台主机独立内存保护（危急时停止该主机上的模型）
                    running_list = [m for m in host_models if m.get("status") in ("running", "loading")]
                    check_memory_protection(mem_info, running_list, host_id=hid)
                except Exception as e:
                    print(f"[MODEL] {hid} ERROR: {e}", flush=True)
                    if isinstance(e, (ConnectionError, OSError)):
                        _handle_ssh_error(hid, "model_status_loop 异常")

            with models_lock:
                models_state["models"] = all_models
                models_state["slim_models"] = _build_slim_models(all_models)
                models_state["active_model"] = active
                models_state["last_update"] = time.time()
                models_state["memory"] = primary_mem

            # 健康告警检测
            check_model_alert(active, all_models)
            # LiteLLM 自动联动（LiteLLM 仅部署在主主机）
            active_model = next((m for m in all_models if m.get("id") == active), None)
            if active_model and model_host(active_model) == PRIMARY_HOST:
                sync_litellm_config(active, all_models)

        except Exception as e:
            print(f"[MODEL] ERROR: {e}", flush=True)

        # 断连时降低轮询频率，避免无效压力
        sleep_time = 10 if ssh_state["status"] == "connected" else 30
        time.sleep(sleep_time)


# ============ LiteLLM 状态采集 ============
def _usage_num(v, default=0):
    """宽松数字 coercion：int/float 原样，数字字符串解析，其余 default"""
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return default
    return default


def _aggregate_usage(sections: dict) -> dict:
    """聚合 LiteLLM 用量数据（纯函数，Node/单测可直接喂 sections）。

    复刻自 OpenRouter / new-api 类网关的用量分析。LiteLLM 用量端点有两种形状：
    - /spend/logs: [{model, spend, total_tokens, ...}, ...]（每条一次请求）
    - /global/activity: {models: [...]} 或 {logs: [...]}（已按模型聚合，带 requests）
    没开 database_url 时端点返回错误对象/空 —— enabled=False，前端展示开启指引。
    """
    entries = []
    for key in ("SPEND", "ACTIVITY"):
        parsed = _safe_json_loads(sections.get(key, "") or "", None)
        if isinstance(parsed, list):
            entries.extend(parsed)
        elif isinstance(parsed, dict):
            entries.extend(parsed.get("logs") or parsed.get("data") or parsed.get("models") or [])
    models = {}
    total = {"requests": 0, "tokens": 0, "spend": 0.0}
    for e in entries:
        if not isinstance(e, dict):
            continue
        model = e.get("model") or e.get("model_group") or e.get("model_id") or "unknown"
        req = _usage_num(e.get("requests", e.get("n_requests")), 1)  # spend/logs 每条即一次请求
        tok = _usage_num(e.get("total_tokens", e.get("tokens")), 0)
        spend = _usage_num(e.get("spend"), 0)
        agg = models.setdefault(model, {"model": model, "requests": 0, "tokens": 0, "spend": 0.0})
        agg["requests"] += req
        agg["tokens"] += tok
        agg["spend"] += spend
        total["requests"] += req
        total["tokens"] += tok
        total["spend"] += spend
    out_models = sorted(models.values(), key=lambda m: m["requests"], reverse=True)
    for m in out_models:
        m["requests"] = int(m["requests"])
        m["tokens"] = int(m["tokens"])
        m["spend"] = round(m["spend"], 6)
    return {
        "enabled": bool(out_models),
        "total": {
            "requests": int(total["requests"]),
            "tokens": int(total["tokens"]),
            "spend": round(total["spend"], 6),
        },
        "models": out_models,
    }


def litellm_status_loop():
    """定期检查 LiteLLM 状态（单次 SSH 调用）"""
    while True:
        try:
            raw = ssh_exec(
                "echo '===PS==='; ps aux | grep litellm | grep -v grep | head -3; "
                "echo '===HEALTH==='; curl -s -m 5 http://127.0.0.1:4000/health 2>/dev/null; "
                "echo '===MODELS==='; curl -s -m 5 http://127.0.0.1:4000/v1/models 2>/dev/null; "
                "echo '===ACTIVITY==='; curl -s -m 5 http://127.0.0.1:4000/global/activity 2>/dev/null; "
                "echo '===SPEND==='; curl -s -m 5 'http://127.0.0.1:4000/spend/logs?limit=200' 2>/dev/null",
                timeout=15
            )
            sections = _parse_sections(raw)

            ps_out = sections.get("PS", "")
            litellm_running = "litellm" in ps_out
            pid = None
            if litellm_running:
                for line in ps_out.splitlines():
                    cols = line.split()
                    if len(cols) > 1:
                        pid = cols[1]
                        break

            healthy_count = unhealthy_count = 0
            models_list = []
            if litellm_running:
                health = _safe_json_loads(sections.get("HEALTH", "{}"), {})
                healthy_count = health.get("healthy_count", 0)
                unhealthy_count = health.get("unhealthy_count", 0)
                models_data = _safe_json_loads(sections.get("MODELS", "{}"), {})
                models_list = [m.get("id", "?") for m in models_data.get("data", [])]

            usage = _aggregate_usage(sections)
            with litellm_lock:
                litellm_state["running"] = litellm_running
                litellm_state["pid"] = pid
                litellm_state["healthy_count"] = healthy_count
                litellm_state["unhealthy_count"] = unhealthy_count
                litellm_state["models"] = models_list
                litellm_state["last_update"] = time.time()
            with usage_lock:
                usage["last_update"] = time.time()
                usage_state.clear()
                usage_state.update(usage)

        except Exception as e:
            print(f"[LITELLM] ERROR: {e}", flush=True)
            if isinstance(e, (ConnectionError, OSError)):
                _handle_ssh_error(PRIMARY_HOST, "litellm_status_loop 异常")

        sleep_time = 15 if ssh_state["status"] == "connected" else 30
        time.sleep(sleep_time)


# ============ 服务管理操作 ============
def restart_litellm() -> dict:
    """重启 LiteLLM"""
    try:
        _restart_litellm_process()
        return {"success": True, "message": "LiteLLM 正在重启..."}
    except Exception as e:
        return {"success": False, "error": str(e)}


def restart_vllm() -> dict:
    """重启 vLLM Docker 容器"""
    try:
        # 查找推理相关容器（vllm/sglang/qwen）
        raw = ssh_exec(
            "docker ps --format '{{.Names}}|{{.Image}}' 2>/dev/null | grep -iE 'vllm|sglang|qwen|model' | head -5",
            timeout=5
        )
        running = []
        for line in raw.strip().splitlines():
            parts = line.split("|")
            if parts and parts[0].strip():
                running.append(parts[0].strip())
        if not running:
            return {"success": False, "error": "没有运行中的推理容器"}
        # 重启第一个找到的
        container = running[0]
        ssh_exec(f"docker restart {container} 2>&1", timeout=15)
        return {"success": True, "message": f"推理容器 {container} 正在重启（约 3-5 分钟加载模型）..."}
    except Exception as e:
        return {"success": False, "error": str(e)}


def get_service_log(service: str, lines: int = 50) -> dict:
    """获取服务日志"""
    # 白名单验证 service 参数
    allowed_services = ("litellm", "vllm", "docker", "llamacpp")
    if service not in allowed_services:
        return {"success": False, "error": f"Unknown service: {service}"}
    lines = max(1, min(int(lines), 200))  # 限制日志行数
    try:
        if service == "litellm":
            log = ssh_exec(f"tail -{lines} /tmp/litellm.log 2>&1", timeout=5)
        elif service == "vllm":
            # 动态查找运行中的推理容器
            raw = ssh_exec(
                "docker ps --format '{{.Names}}|{{.Image}}' 2>/dev/null | grep -iE 'vllm|sglang|qwen|model' | head -1 | cut -d'|' -f1",
                timeout=5
            )
            container = raw.strip() or "qwen36-27b"
            log = ssh_exec(f"docker logs {container} --tail {lines} 2>&1", timeout=5)
        elif service == "docker":
            log = ssh_exec("docker ps -a --format '{{.Names}} | {{.Status}} | {{.Image}}' 2>&1", timeout=5)
        elif service == "llamacpp":
            log = ssh_exec("cat /tmp/llamacpp-*.log 2>/dev/null | tail -{} || echo '无 llama.cpp 日志'".format(lines), timeout=5)
        return {"success": True, "log": log}
    except Exception as e:
        return {"success": False, "error": str(e)}


def test_inference(prompt: str, model: str = None) -> dict:
    """在服务器上测试推理（通过 LiteLLM 端口 4000）"""
    try:
        if not model:
            # 使用 LiteLLM 中第一个可用模型
            with litellm_lock:
                litellm_models = litellm_state.get("models", [])
            if litellm_models:
                model = litellm_models[0]
            else:
                return {"success": False, "error": "LiteLLM 无可用模型，请先启动模型和 LiteLLM"}
        # 安全校验: model 只允许字母数字和常见模型路径字符
        if not re.match(r'^[a-zA-Z0-9._/\-]+$', model):
            return {"success": False, "error": "无效的模型名称"}
        # 截断过长 prompt 防止命令溢出
        prompt = prompt[:500]
        # 使用 base64 编码 prompt 避免 shell 注入
        payload = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 100
        })
        b64_payload = base64.b64encode(payload.encode()).decode()
        cmd = (
            f"echo '{b64_payload}' | base64 -d | "
            f"curl -s -m 30 http://127.0.0.1:4000/v1/chat/completions "
            f"-H 'Content-Type: application/json' -d @-"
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
            "model": model,
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def start_model(model_id: str, backend: str = None) -> dict:
    return _launch_model(model_id, backend, action="启动")


def switch_model(model_id: str, backend: str = None) -> dict:
    return _launch_model(model_id, backend, action="切换")


def _stop_other_models_on_host(models, model_id, host_id, backends, target_backend):
    """停止同主机上其他模型及当前模型的其他后端，返回是否停止了任何进程"""
    # docker 的 --format 是 Go 模板，必须单花括号；本行是普通字符串（非 f-string/format），
    # 写成四重花括号时 docker 解析报错、stderr 被丢弃，running_containers 恒为空集，
    # 导致启动/切换前永远不停其他模型的 Docker 容器。
    running_raw = exec_on(host_id, "docker ps --format '{{.Names}}' 2>/dev/null", timeout=5).strip()
    running_containers = set(running_raw.splitlines()) if running_raw else set()

    stopped_any = False
    for m in models:
        if m["id"] != model_id and model_host(m) == host_id:
            for b_cfg in m.get("backends", {}).values():
                cname = b_cfg.get("container_name", "")
                if (cname and cname in running_containers) or (not cname and b_cfg.get("stop_cmd")):
                    try:
                        exec_on(host_id, b_cfg.get("stop_cmd", "true"), timeout=10)
                        stopped_any = True
                    except Exception:
                        pass
    # 停止当前模型的其他后端
    for b_name, b_cfg in backends.items():
        if b_name != target_backend:
            cname = b_cfg.get("container_name", "")
            if cname and cname in running_containers:
                try:
                    exec_on(host_id, b_cfg.get("stop_cmd", "true"), timeout=10)
                    stopped_any = True
                except Exception:
                    pass
    return stopped_any


def _check_launch_safety(host_id, model, gpu_vendor):
    """检查内存和 GPU 显存是否满足启动条件，返回 (ok, error_msg)"""
    mem_out = exec_on(host_id, "free -g | awk '/^Mem:/{print $2,$7}'", timeout=5).strip()
    try:
        parts = mem_out.split()
        total_gb, avail_gb = int(parts[0]), int(parts[1])
    except (ValueError, TypeError, IndexError):
        total_gb, avail_gb = 0, 0

    model_size_gb = 0
    desc = model.get("description", "")
    size_m = re.search(r'(\d+)\s*G', desc)
    if size_m:
        model_size_gb = int(size_m.group(1))

    if model_size_gb > 50:
        required = model_size_gb + 15
        if avail_gb < required:
            return False, f"大模型保护：{model_size_gb}GB 模型需要至少 {required}GB 可用内存，当前仅 {avail_gb}GB"
        print(f"[LAUNCH] 大模型安全检查通过: 模型{model_size_gb}GB, 可用{avail_gb}GB, 需要{required}GB", flush=True)
    elif avail_gb < 10:
        return False, f"可用内存仅 {avail_gb}GB，不足 10GB"

    if gpu_vendor == "nvidia":
        gpu_out = exec_on(
            host_id,
            "nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits 2>/dev/null | head -1",
            timeout=5
        ).strip()
        if gpu_out and gpu_out != '[N/A]':
            try:
                parts = gpu_out.split(',')
                if len(parts) == 2:
                    gpu_used, gpu_total = float(parts[0]), float(parts[1])
                    if gpu_total > 0 and (gpu_used / gpu_total) > 0.90:
                        return False, f"GPU显存 {gpu_used:.0f}/{gpu_total:.0f} MiB (>90%)"
            except (ValueError, TypeError):
                pass

    return True, ""


def _launch_model(model_id: str, backend: str = None, action: str = "启动") -> dict:
    """统一的模型启动/切换逻辑（停止其他模型 → 安全检查 → 启动目标）"""
    if not start_lock.acquire(timeout=120):
        return {"success": False, "error": "启动锁超时（120s），请重启监控服务"}
    try:
        models = load_models_config()
        model = next((m for m in models if m["id"] == model_id), None)
        if not model:
            return {"success": False, "error": f"Model {model_id} not found"}
        host_id = model_host(model)
        host_cfg = get_host_cfg(host_id)
        gpu_vendor = host_cfg.get("gpu", "nvidia")

        if not backend:
            backend = model.get("default_backend", "vllm")
        backends = model.get("backends", {})
        if backend not in backends:
            backend = model.get("default_backend", next(iter(backends), None))
            if not backend or backend not in backends:
                return {"success": False, "error": "该模型没有可用后端"}

        # 停止其他模型释放显存
        if _stop_other_models_on_host(models, model_id, host_id, backends, backend):
            time.sleep(5)

        # 安全检查
        ok, err = _check_launch_safety(host_id, model, gpu_vendor)
        if not ok:
            return {"success": False, "error": err}

        # 启动
        launch_cmd = backends[backend]['launch_cmd']
        if not launch_cmd.startswith("docker run"):
            launch_cmd = f"nohup {launch_cmd} > /tmp/{model_id}-{backend}.log 2>&1 &"
        exec_on(host_id, launch_cmd, timeout=15)
        return {"success": True, "message": f"{action} {model_id} ({backend})...", "backend": backend, "host": host_id}
    except Exception as e:
        return {"success": False, "error": str(e)}
    finally:
        start_lock.release()


def stop_model(model_id: str) -> dict:
    models = load_models_config()
    model = next((m for m in models if m["id"] == model_id), None)
    if not model:
        return {"success": False, "error": f"Model {model_id} not found"}
    try:
        _stop_all_backends(model)
        return {"success": True, "message": f"Model {model_id} stopped"}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ============ HTML 仪表盘 ============
# 仪表盘 HTML 抽到 templates/dashboard.html，进程启动时读一次（避免每请求读盘）。
# 文件缺失时降级为最小错误页，绝不抛异常阻断服务启动。
_DASHBOARD_PATH = os.path.join(SCRIPT_DIR, "templates", "dashboard.html")


def _build_dashboard_fallback() -> str:
    """模板缺失时的最小降级页；整页用单个括号表达式拼接，防止漏拼接连缀只留第一行"""
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>Spark Monitor</title></head><body style='font-family:sans-serif;padding:2rem'>"
        "<h2>Spark Monitor 面板模板缺失</h2>"
        "<p>请确认 templates/dashboard.html 存在。</p></body></html>"
    )


try:
    with open(_DASHBOARD_PATH, "r", encoding="utf-8") as _f:
        DASHBOARD_HTML = _f.read()
except Exception as _e:
    DASHBOARD_HTML = _build_dashboard_fallback()
    print(f"[WARN] 读取仪表盘模板失败: {_e}", flush=True)



class MonitorHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # Suppress default logging

    def _set_headers(self, content_type="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        # 安全头：限制 CORS 为同源，防止跨站调用
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        if origin and host and origin.endswith(host):
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()

    def _read_body(self):
        try:
            cl = int(self.headers.get("Content-Length", 0))
            if cl > 0:
                body = self.rfile.read(cl).decode("utf-8")
                return _safe_json_loads(body, {})
        except Exception:
            pass
        return {}

    def _json_response(self, data, ensure_ascii=False):
        """统一 JSON 响应写入"""
        self._set_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=ensure_ascii).encode("utf-8"))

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
                    "hosts": dict(cache["hosts"]) if cache["hosts"] else {},
                    "ssh": {
                        "status": ssh_state["status"],
                        "consecutive_failures": ssh_state["consecutive_failures"],
                        "last_success": ssh_state["last_success"],
                        "last_error": ssh_state["last_error"],
                        "last_error_kind": ssh_state.get("last_error_kind", ""),
                        "hint": ssh_state.get("last_error_hint", ""),
                        "cooldown_seconds": ssh_state.get("cooldown_seconds", 0),
                    },
                }
            self._json_response(payload, ensure_ascii=False)

        elif self.path == "/api/models":
            with models_lock:
                payload = {
                    "models": models_state.get("slim_models", []),
                    "active_model": models_state["active_model"],
                    "last_update": models_state["last_update"],
                    "memory": models_state.get("memory", {}),
                }
            self._json_response(payload, ensure_ascii=False)

        elif self.path == "/api/litellm":
            with litellm_lock:
                payload = dict(litellm_state)
            self._json_response(payload, ensure_ascii=False)

        elif self.path == "/api/history":
            self._json_response(_history_snapshot(), ensure_ascii=False)

        elif self.path == "/api/usage":
            with usage_lock:
                payload = dict(usage_state)
            self._json_response(payload, ensure_ascii=False)

        elif self.path.startswith("/api/service/") and self.path.endswith("/log"):
            service = self.path.split("/")[3]
            result = get_service_log(service)
            self._json_response(result, ensure_ascii=False)

        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        body = self._read_body()
        backend = body.get("backend") if isinstance(body, dict) else None

        if self.path.startswith("/api/models/") and self.path.endswith("/start"):
            model_id = self.path.split("/")[3]
            result = start_model(model_id, backend=backend)
            self._json_response(result, ensure_ascii=False)

        elif self.path.startswith("/api/models/") and self.path.endswith("/stop"):
            model_id = self.path.split("/")[3]
            result = stop_model(model_id)
            self._json_response(result, ensure_ascii=False)

        elif self.path.startswith("/api/models/") and self.path.endswith("/switch"):
            model_id = self.path.split("/")[3]
            result = switch_model(model_id, backend=backend)
            self._json_response(result, ensure_ascii=False)

        elif self.path.startswith("/api/service/") and self.path.endswith("/restart"):
            service = self.path.split("/")[3]
            if service == "litellm":
                result = restart_litellm()
            elif service == "vllm":
                result = restart_vllm()
            else:
                result = {"success": False, "error": f"Unknown service: {service}"}
            self._json_response(result, ensure_ascii=False)

        elif self.path == "/api/test":
            prompt = body.get("prompt", "reply PONG") if isinstance(body, dict) else "reply PONG"
            model = body.get("model") if isinstance(body, dict) else None
            result = test_inference(prompt, model=model)
            self._json_response(result, ensure_ascii=False)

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
    print(f"  主机: {', '.join(h['id'] + ('*' if h.get('primary') else '') for h in HOSTS if h.get('enabled'))}", flush=True)
    print(f"  主主机目标: {SSH_HOST}:{SSH_PORT}", flush=True)
    print("=" * 60, flush=True)

    with models_lock:
        models_state["models"] = load_models_config()
        models_state["slim_models"] = _build_slim_models(models_state["models"])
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
