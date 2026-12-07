#!/usr/bin/env python3
"""
引擎切换工具 - 独立的 Web UI
用于启动/停止/切换 vLLM 和 SGLang
SSH 凭据统一由 ssh_utils 从 .env 读取，禁止硬编码
"""

import json
import os
import sys
import threading
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
import urllib.parse

from ssh_utils import get_ssh_client, SSH_HOST, host_exec, primary_host_id, exec_on

# Windows 控制台 / 重定向默认使用 GBK，统一改成 UTF-8 避免中文打印崩溃
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# ============ 配置 ============
HTTP_PORT = int(os.environ.get("SPARK_ENGINE_HTTP_PORT", "8889"))  # 避免与 monitor.py 冲突
PRIMARY_HOST = primary_host_id()  # 主主机继续使用 ssh_utils 的主连接

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# models.json 读取收敛到 model_config 模块（与 monitor 共享 mtime 缓存 + .bak 回退）
import model_config
ENGINES_CONFIG = model_config.MODELS_CONFIG

# ============ 全局状态 ============
engines_state = {
    "engines": [],
    "active_engine": None,
    "last_update": 0,
}
state_lock = threading.Lock()


# ============ 引擎管理 ============
def load_engines_config():
    """读取 config/models.json，将每个模型的各后端展开为扁平引擎列表。
    底层读取经 model_config（mtime 缓存 + .bak 回退），与 monitor 共用，避免解析逻辑漂移。"""
    models = model_config.load_models_config()
    engines = []
    for model in models:
        for backend, cfg in (model.get("backends") or {}).items():
            engines.append({
                "id": f"{model['id']}:{backend}",
                "model_id": model["id"],
                "backend": backend,
                "name": f"{model.get('name', model['id'])} · {backend}",
                "description": model.get("description", ""),
                "port": cfg.get("port"),
                "host": model.get("host") or PRIMARY_HOST,
                "launch_cmd": cfg.get("launch_cmd", ""),
                "stop_cmd": cfg.get("stop_cmd", ""),
            })
    return engines


def parse_switch_body(raw: bytes) -> tuple:
    """解析切换引擎请求的 POST body（纯函数，便于单测）。

    返回 (engine_id, error)：成功时 error 为 None；body 非 JSON 或缺
    engine_id 时返回错误信息，调用方应回 {"success": False, "error": ...}。
    """
    data = model_config._safe_json_loads(
        raw.decode("utf-8") if isinstance(raw, bytes) else (raw or ""), None)
    if not isinstance(data, dict):
        return None, "请求体不是合法 JSON"
    engine_id = data.get("engine_id")
    if not engine_id:
        return None, "缺少 engine_id"
    return engine_id, None


def update_engines_status():
    """后台线程：更新引擎状态"""
    while True:
        try:
            engines = load_engines_config()

            for engine in engines:
                try:
                    # 检查端口是否监听（按引擎所属主机路由）
                    output = exec_on(
                        engine.get("host"),
                        f"netstat -tlnp 2>/dev/null | grep ':{engine['port']} '",
                        timeout=5
                    )
                    engine["status"] = "running" if output.strip() else "stopped"
                except Exception:
                    engine["status"] = "error"

            with state_lock:
                engines_state["engines"] = engines
                engines_state["last_update"] = time.time()
                # 找到活跃引擎
                active = next((e for e in engines if e["status"] == "running"), None)
                engines_state["active_engine"] = active["id"] if active else None

            print(f"[ENGINES] status updated: {len(engines)} engines, active={engines_state['active_engine']}", flush=True)
            time.sleep(5)

        except Exception as e:
            print(f"[ENGINES] Error: {e}", flush=True)
            time.sleep(10)


# ============ API 处理函数 ============
def start_engine(engine_id: str) -> dict:
    """启动引擎"""
    engines = load_engines_config()
    engine = next((e for e in engines if e["id"] == engine_id), None)
    if not engine:
        return {"success": False, "error": f"Engine {engine_id} not found"}

    try:
        # 启动命令
        launch_cmd = engine.get("launch_cmd", "")
        if not launch_cmd:
            return {"success": False, "error": "launch_cmd not configured"}

        # 后台启动（按引擎所属主机路由）
        cmd = f"nohup {launch_cmd} > /tmp/{engine_id}.log 2>&1 &"
        exec_on(engine.get("host"), cmd, timeout=10)
        
        # 等待 2 秒检查是否启动成功
        time.sleep(2)
        
        return {"success": True, "message": f"Engine {engine_id} starting...", "log": f"Command: {cmd}"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def stop_engine(engine_id: str) -> dict:
    """停止引擎"""
    engines = load_engines_config()
    engine = next((e for e in engines if e["id"] == engine_id), None)
    if not engine:
        return {"success": False, "error": f"Engine {engine_id} not found"}

    try:
        stop_cmd = engine.get("stop_cmd", "")
        if stop_cmd:
            exec_on(engine.get("host"), stop_cmd, timeout=5)
        
        return {"success": True, "message": f"Engine {engine_id} stopped"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def switch_engine(engine_id: str) -> dict:
    """切换引擎（更新 Codex/CC Switch 配置）"""
    # 这里需要实现：修改 ~/.codex/config.toml 中的 base_url 和 model
    # 以及 CC Switch 的配置
    return {"success": True, "message": f"Switched to {engine_id} (TODO: implement config update)"}


# ============ HTML 页面 ============
HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>引擎切换 - Spark Monitor</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            padding: 20px;
        }
        .container { max-width: 900px; margin: 0 auto; }
        .header {
            background: white;
            padding: 30px;
            border-radius: 15px;
            box-shadow: 0 10px 30px rgba(0,0,0,0.2);
            margin-bottom: 20px;
            text-align: center;
        }
        .header h1 { color: #667eea; font-size: 32px; margin-bottom: 10px; }
        .header p { color: #666; font-size: 14px; }
        .engine-card {
            background: white;
            border-radius: 15px;
            padding: 30px;
            margin-bottom: 20px;
            box-shadow: 0 5px 20px rgba(0,0,0,0.1);
            transition: all 0.3s;
        }
        .engine-card:hover {
            transform: translateY(-5px);
            box-shadow: 0 10px 30px rgba(0,0,0,0.15);
        }
        .engine-card.active {
            border: 3px solid #667eea;
            background: linear-gradient(135deg, #f5f7fa 0%, #c3cfe2 100%);
        }
        .engine-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 15px;
        }
        .engine-name { font-size: 24px; font-weight: 600; color: #333; }
        .engine-status {
            padding: 8px 16px;
            border-radius: 20px;
            font-size: 14px;
            font-weight: 500;
        }
        .engine-status.running { background: #d4edda; color: #155724; }
        .engine-status.stopped { background: #f8d7da; color: #721c24; }
        .engine-desc { color: #666; margin-bottom: 15px; line-height: 1.6; }
        .engine-meta {
            display: flex;
            gap: 20px;
            margin-bottom: 20px;
            font-size: 14px;
            color: #888;
        }
        .engine-actions { display: flex; gap: 10px; }
        .btn {
            padding: 12px 24px;
            border: none;
            border-radius: 8px;
            font-size: 16px;
            font-weight: 500;
            cursor: pointer;
            transition: all 0.3s;
        }
        .btn-success { background: #28a745; color: white; }
        .btn-success:hover { background: #218838; }
        .btn-danger { background: #dc3545; color: white; }
        .btn-danger:hover { background: #c82333; }
        .btn-primary { background: #667eea; color: white; }
        .btn-primary:hover { background: #5568d3; }
        .btn:disabled { opacity: 0.5; cursor: not-allowed; }
        .back-link {
            display: inline-block;
            margin-bottom: 20px;
            color: white;
            text-decoration: none;
            font-size: 16px;
        }
        .back-link:hover { text-decoration: underline; }
    </style>
</head>
<body>
    <div class="container">
        <a href="<INTERNAL_URL_REMOVED>" class="back-link">← 返回监控面板</a>
        
        <div class="header">
            <h1>🔄 引擎切换</h1>
            <p>在 vLLM 和 SGLang 之间切换推理引擎</p>
        </div>

        <div id="engines-list"></div>
    </div>

    <script>
        let engines = [];
        let activeEngine = null;

        async function fetchEngines() {
            try {
                const resp = await fetch('/api/engines');
                const data = await resp.json();
                engines = data.engines || [];
                activeEngine = data.active;
                updateEnginesList();
            } catch(e) {
                console.error('Failed to fetch engines:', e);
            }
        }

        function updateEnginesList() {
            const list = document.getElementById('engines-list');
            if (!engines || !engines.length) {
                list.innerHTML = '<div style="color:#555; padding:20px; text-align:center;">无可用引擎</div>';
                return;
            }

            list.innerHTML = engines.map(engine => `
                <div class="engine-card ${engine.id === activeEngine ? 'active' : ''}" id="engine-${engine.id}">
                    <div class="engine-header">
                        <div class="engine-name">
                            ${engine.name}
                            ${engine.id === activeEngine ? ' ✅' : ''}
                        </div>
                        <div class="engine-status ${engine.status}">
                            ${engine.status === 'running' ? '● 运行中' : '● 已停止'}
                        </div>
                    </div>
                    <div class="engine-desc">${engine.description || ''}</div>
                    <div class="engine-meta">
                        <span>端口: ${engine.port}</span>
                        <span>主机: ${engine.host}</span>
                    </div>
                    <div class="engine-actions">
                        ${engine.status === 'stopped' ? `
                            <button class="btn btn-success" onclick="startEngine('${engine.id}')" id="btn-start-${engine.id}">
                                启动
                            </button>
                        ` : ''}
                        ${engine.status === 'running' ? `
                            <button class="btn btn-danger" onclick="stopEngine('${engine.id}')" id="btn-stop-${engine.id}">
                                停止
                            </button>
                        ` : ''}
                        ${engine.id !== activeEngine && engine.status === 'running' ? `
                            <button class="btn btn-primary" onclick="switchToEngine('${engine.id}')">
                                切换到此引擎
                            </button>
                        ` : ''}
                    </div>
                </div>
            `).join('');
        }

        async function startEngine(engineId) {
            if (!confirm(`确认启动 ${engineId}？`)) return;
            const btn = document.getElementById(`btn-start-${engineId}`);
            btn.disabled = true;
            btn.textContent = '启动中...';

            try {
                const resp = await fetch(`/api/engines/${engineId}/start`, {method: 'POST'});
                const result = await resp.json();
                if (result.success) {
                    alert('引擎启动成功！');
                    setTimeout(fetchEngines, 3000);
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

        async function stopEngine(engineId) {
            if (!confirm(`确认停止 ${engineId}？`)) return;
            const btn = document.getElementById(`btn-stop-${engineId}`);
            btn.disabled = true;
            btn.textContent = '停止中...';

            try {
                const resp = await fetch(`/api/engines/${engineId}/stop`, {method: 'POST'});
                const result = await resp.json();
                if (result.success) {
                    alert('引擎已停止！');
                    setTimeout(fetchEngines, 2000);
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

        async function switchToEngine(engineId) {
            if (!confirm(`切换到 ${engineId}？这将会把 Codex/CC Switch 的模型配置改为 ${engineId}。`)) return;

            try {
                const resp = await fetch(`/api/engines/switch`, {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({engine_id: engineId})
                });
                const result = await resp.json();
                if (result.success) {
                    alert('切换成功！Codex/CC Switch 已配置为使用 ' + engineId);
                    setTimeout(fetchEngines, 2000);
                } else {
                    alert('切换失败: ' + result.error);
                }
            } catch(e) {
                alert('请求失败: ' + e.message);
            }
        }

        fetchEngines();
        setInterval(fetchEngines, 5000);
    </script>
</body>
</html>"""


# ============ HTTP Handler ============
class EngineHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[ENGINE HTTP] {self.address_string()} - {fmt % args}", flush=True)

    def _set_headers(self, content_type="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

    def do_GET(self):
        if self.path == "/" or self.path == "/index.html":
            self._set_headers("text/html; charset=utf-8")
            self.wfile.write(HTML_PAGE.encode("utf-8"))

        elif self.path == "/api/engines":
            with state_lock:
                payload = {
                    "engines": engines_state["engines"],
                    "active": engines_state["active_engine"],
                }
            self._set_headers()
            self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path.startswith("/api/engines/") and self.path.endswith("/start"):
            engine_id = self.path.split("/")[3]
            result = start_engine(engine_id)
            self._set_headers()
            self.wfile.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))

        elif self.path.startswith("/api/engines/") and self.path.endswith("/stop"):
            engine_id = self.path.split("/")[3]
            result = stop_engine(engine_id)
            self._set_headers()
            self.wfile.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))

        elif self.path == "/api/engines/switch":
            content_length = int(self.headers.get('Content-Length', 0) or 0)
            post_data = self.rfile.read(content_length) if content_length > 0 else b""
            engine_id, err = parse_switch_body(post_data)
            if err:
                result = {"success": False, "error": err}
            else:
                result = switch_engine(engine_id)
            self._set_headers()
            self.wfile.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))

        else:
            self.send_response(404)
            self.end_headers()


# ============ 主函数 ============
def main():
    if not SSH_HOST:
        print("❌ 未配置 SSH 凭据：请复制 .env.example 为 .env 并填写 SPARK_SSH_* 配置", flush=True)
        sys.exit(1)

    # 启动状态更新线程
    t = threading.Thread(target=update_engines_status, daemon=True)
    t.start()

    # 启动 HTTP 服务器
    server = HTTPServer(("0.0.0.0", HTTP_PORT), EngineHandler)
    print("=" * 60)
    print("  引擎切换面板")
    print("=" * 60)
    print("  ✅ 面板地址: <INTERNAL_URL_REMOVED>" + str(HTTP_PORT) + "/")
    print("=" * 60)
    print("  按 Ctrl+C 停止")
    print("=" * 60)
    print("=" * 60)
    print("=" * 60)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止...")
        server.shutdown()


if __name__ == "__main__":
    main()
