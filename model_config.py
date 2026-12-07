"""models.json 配置的共享读写层。

monitor.py 与 engine_switcher.py 共同依赖此模块，避免两边解析逻辑漂移：
- 路径解析：遵循 SPARK_MODELS_CONFIG 环境变量（限项目目录内），否则 config/models.json
- 读取：mtime 缓存（配置未变时跳过文件读取与 JSON 解析）+ .bak 回退（损坏时从备份恢复）
- 写入：原子写（.tmp → fsync → 原子 replace）+ 备份 .bak + 缓存失效

视图差异由各自处理：monitor 取 "模型→backends 嵌套"，engine_switcher 自行展开为扁平引擎列表。
本模块只负责底层读取/写入，返回原始 models 列表。
"""
import json
import os
import shutil

# ============ 路径解析 ============
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODELS_BASE_DIR = "/home/nvdspk01/models"


def resolve_models_config_path() -> str:
    """解析 models.json 路径：SPARK_MODELS_CONFIG 越界则忽略，否则项目内 config/models.json。"""
    env = os.environ.get("SPARK_MODELS_CONFIG", "")
    if env:
        real = os.path.realpath(env)
        if real.startswith(SCRIPT_DIR + os.sep):
            return real
        print(f"[CONFIG] SPARK_MODELS_CONFIG 越界，忽略: {env}", flush=True)
    return os.path.join(SCRIPT_DIR, "config", "models.json")


MODELS_CONFIG = resolve_models_config_path()

# ============ mtime 缓存 ============
_models_cache = {"mtime": 0, "data": []}


def invalidate_models_cache():
    """使 mtime 缓存失效，下次 load_models_config 重新读取。save 后调用。"""
    _models_cache["mtime"] = 0


def _safe_json_loads(text: str, default=None):
    """安全 JSON 解析，失败返回默认值"""
    if not text:
        return default if default is not None else {}
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError):
        return default if default is not None else {}


# ============ 读取 ============
def load_models_config() -> list:
    """读取 config/models.json 的 models 列表（mtime 缓存 + .bak 回退）。

    返回 config["models"]（list）；文件缺失返回 []；解析失败且无备份返回 []。
    """
    if not os.path.exists(MODELS_CONFIG):
        _models_cache["mtime"] = 0
        _models_cache["data"] = []
        return []
    try:
        mt = os.path.getmtime(MODELS_CONFIG)
        if mt == _models_cache["mtime"]:
            return _models_cache["data"]
        with open(MODELS_CONFIG, "r", encoding="utf-8") as f:
            config = json.load(f)
        data = config.get("models", [])
        _models_cache["mtime"] = mt
        _models_cache["data"] = data
        return data
    except (json.JSONDecodeError, IOError) as e:
        print(f"[CONFIG] 配置文件解析失败: {e}", flush=True)
        bak = MODELS_CONFIG + ".bak"
        if os.path.exists(bak):
            try:
                with open(bak, "r", encoding="utf-8") as f:
                    config = json.load(f)
                print("[CONFIG] 已从备份恢复", flush=True)
                return config.get("models", [])
            except Exception:
                pass
        return []


# ============ 写入 ============
def save_models_config(models: list, models_base_dir: str = None):
    """将模型列表写回 config/models.json（原子写入防止损坏）。

    models_base_dir 默认取 SPARK_MODELS_DIR 环境变量；由 monitor 传入其
    SERVER_MODELS_DIR 以保留原行为（engine_switcher 不写配置，故不影响）。
    """
    base_dir = models_base_dir if models_base_dir is not None else os.environ.get("SPARK_MODELS_DIR", DEFAULT_MODELS_BASE_DIR)
    config = {
        "comment": "Spark 服务器可用模型配置 - 在监控面板中切换，支持 vllm / sglang 双后端",
        "path_note": "model_path 是 Docker 容器内路径（挂载 -v /home/nvdspk01/models:/models），主机实际路径为 /home/nvdspk01/models/...",
        "models": models,
        "default_model": models[0]["id"] if models else "",
        "models_base_dir": base_dir,
    }
    tmp_path = MODELS_CONFIG + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        # 备份旧文件后原子替换
        if os.path.exists(MODELS_CONFIG):
            shutil.copy2(MODELS_CONFIG, MODELS_CONFIG + ".bak")
        os.replace(tmp_path, MODELS_CONFIG)
        invalidate_models_cache()  # 使缓存失效，下次重新读取
        print(f"[CONFIG] 模型配置已保存 ({len(models)} 个模型)", flush=True)
    except Exception as e:
        print(f"[CONFIG] 保存失败: {e}", flush=True)
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
