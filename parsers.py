"""远端命令输出的纯解析函数（无全局状态、无 I/O）。

从 monitor.py 抽出：输入是 ===SECTION=== 分隔的文本，输出是普通 dict / list，
便于单测直接喂字符串样本，不必起 SSH 或打补丁。
"""
import json
import os
import re

from model_config import _safe_json_loads  # 单一来源：与 monitor / engine_switcher 共用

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
            elif "used memory" in lk:  # 真实 rocm-smi 键为 'VRAM Total Used Memory (B)'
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
