"""
monitor.py 核心路径最小验证覆盖
覆盖：_parse_sections, _to_num, parse_raw, check_model_alert, check_memory_protection, generate_model_config
"""
import json
import logging
import os
import sys
import time
import pytest

# 确保能导入 monitor 模块
sys.path.insert(0, os.path.dirname(__file__))

from monitor import (
    _parse_sections,
    _to_num,
    parse_raw,
    check_model_alert,
    check_memory_protection,
    generate_model_config,
    alert_state,
    mem_protect_state,
    MEM_CRITICAL_GB,
    MEM_WARNING_GB,
)


# ============ _parse_sections ============
class TestParseSections:
    def test_basic_sections(self):
        text = (
            "===HOSTNAME===\nmyhost\n"
            "===MEM===\nMem: 64000 32000\n"
            "===END===\n"
        )
        result = _parse_sections(text)
        assert result["HOSTNAME"] == "myhost"
        assert "Mem: 64000 32000" in result["MEM"]

    def test_empty_text(self):
        assert _parse_sections("") == {}

    def test_no_section_markers(self):
        assert _parse_sections("just some text\nno markers") == {}

    def test_section_with_empty_content(self):
        text = "===EMPTY===\n===NEXT===\ndata\n"
        result = _parse_sections(text)
        assert result["EMPTY"] == ""
        assert result["NEXT"] == "data"


# ============ _to_num ============
class TestToNum:
    def test_integer_string(self):
        assert _to_num("42") == 42.0

    def test_float_string(self):
        assert _to_num("3.14") == 3.14

    def test_string_with_units(self):
        assert _to_num("85 %") == 85.0

    def test_empty_string_returns_default(self):
        assert _to_num("") == 0
        assert _to_num("", default=99) == 99

    def test_non_numeric_returns_default(self):
        assert _to_num("abc", default=-1) == -1

    def test_mixed_content(self):
        assert _to_num("temp: 43°C") == 43.0


# ============ parse_raw ============
class TestParseRaw:
    SAMPLE_OUTPUT = """===HOSTNAME===
dgx-spark
===UPTIME===
 10:30:00 up 5 days,  3:20,  1 user,  load average: 1.23, 2.34, 3.45
===LOAD===
1.23 2.34 3.45
===MEM===
              total        used        free      shared  buff/cache   available
Mem:       65536000    32768000    16384000     1024000     16384000    32768000
===DISK===
/dev/nvme0n1   2.0T  500G  1.5T  25% /
===GPU===
0, NVIDIA GB10, 43, 0 %, 0 %, [N/A], [N/A], 11.14 W
===GPU_PROC===
none
===THERMAL===
/sys/class/thermal/thermal_zone0/temp  45000
===TOP===
  PID USER     %CPU %MEM COMMAND
 1001 nvdspk01  5.2  2.1 python3
===DOCKER===
qwen36-27b|Up 2 hours|vllm/vllm-openai:latest
===END===
"""

    def test_hostname(self):
        result = parse_raw(self.SAMPLE_OUTPUT)
        assert result["hostname"] == "dgx-spark"

    def test_load(self):
        result = parse_raw(self.SAMPLE_OUTPUT)
        assert result["load"] == [1.23, 2.34, 3.45]

    def test_memory(self):
        result = parse_raw(self.SAMPLE_OUTPUT)
        assert result["mem"]["total"] == 65536000
        assert result["mem"]["used"] == 32768000
        assert result["mem"]["percent"] > 0

    def test_disk(self):
        result = parse_raw(self.SAMPLE_OUTPUT)
        assert result["disk"]["percent"] == 25

    def test_gpu(self):
        result = parse_raw(self.SAMPLE_OUTPUT)
        assert result["gpu"]["name"] == "NVIDIA GB10"
        assert result["gpu"]["temp"] == 43.0
        assert result["gpu"]["power"] == 11.14

    def test_docker(self):
        result = parse_raw(self.SAMPLE_OUTPUT)
        assert len(result["docker"]) == 1
        assert result["docker"][0]["name"] == "qwen36-27b"

    def test_thermal(self):
        result = parse_raw(self.SAMPLE_OUTPUT)
        assert len(result["thermal"]) == 1
        assert result["thermal"][0]["temp"] == 45.0  # 45000/1000

    def test_top_procs(self):
        result = parse_raw(self.SAMPLE_OUTPUT)
        assert len(result["top_procs"]) == 1
        assert result["top_procs"][0]["cpu"] == 5.2

    def test_empty_input(self):
        result = parse_raw("")
        assert result["hostname"] == ""
        assert result["mem"]["total"] == 0

    def test_gpu_proc_none(self):
        result = parse_raw(self.SAMPLE_OUTPUT)
        assert result["gpu_procs"] == []


# ============ check_model_alert ============
class TestCheckModelAlert:
    def setup_method(self):
        alert_state["model_was_running"] = False
        alert_state["last_alert_time"] = 0
        alert_state["last_model_name"] = ""

    def test_no_alert_when_no_model_was_running(self):
        check_model_alert(None, [])
        assert alert_state["model_was_running"] is False

    def test_alert_when_model_goes_down(self, monkeypatch):
        """模型从运行变为停止，应触发告警"""
        alert_state["model_was_running"] = True
        alert_state["last_model_name"] = "test-model"

        sent = []
        monkeypatch.setattr("monitor.send_alert", lambda msg: sent.append(msg))

        check_model_alert(None, [])
        assert len(sent) == 1
        assert "test-model" in sent[0]

    def test_no_alert_when_model_stays_running(self, monkeypatch):
        """模型持续运行，不触发告警"""
        alert_state["model_was_running"] = True
        alert_state["last_model_name"] = "test-model"

        sent = []
        monkeypatch.setattr("monitor.send_alert", lambda msg: sent.append(msg))

        models = [{"id": "test-model", "name": "test-model", "status": "running"}]
        check_model_alert("test-model", models)
        assert len(sent) == 0

    def test_records_running_model_name(self):
        """记录当前运行模型名称"""
        models = [{"id": "m1", "name": "Model-One", "status": "running"}]
        check_model_alert("m1", models)
        assert alert_state["last_model_name"] == "Model-One"
        assert alert_state["model_was_running"] is True


# ============ check_memory_protection ============
class TestCheckMemoryProtection:
    def setup_method(self):
        mem_protect_state["last_action_time"] = 0
        mem_protect_state["last_warning_time"] = 0

    def test_no_action_when_memory_sufficient(self, monkeypatch):
        """内存充足时不触发任何保护"""
        stopped = []
        monkeypatch.setattr("monitor.ssh_exec", lambda *a, **kw: "")
        monkeypatch.setattr("monitor.send_alert", lambda msg: None)

        mem_info = {"avail_gb": 20, "total_gb": 64}
        running = [{"id": "m1", "backends": {"vllm": {"stop_cmd": "docker stop x"}}}]
        check_memory_protection(mem_info, running)
        # 不应停止任何模型
        assert mem_protect_state["last_action_time"] == 0

    def test_critical_memory_stops_models(self, monkeypatch):
        """内存危急时自动停止所有运行中模型"""
        stopped_cmds = []

        def fake_exec_on(host_id, cmd, **kw):
            stopped_cmds.append(cmd)
            return ""

        monkeypatch.setattr("monitor.exec_on", fake_exec_on)
        monkeypatch.setattr("monitor.send_alert", lambda msg: None)

        mem_info = {"avail_gb": 2, "total_gb": 64}
        running = [{"id": "m1", "backends": {"vllm": {"stop_cmd": "docker stop m1"}}}]
        check_memory_protection(mem_info, running)
        assert len(stopped_cmds) > 0
        assert mem_protect_state["last_action_time"] > 0

    def test_warning_level_sends_alert(self, monkeypatch):
        """内存偏低时发送告警但不停止模型"""
        alerts = []
        monkeypatch.setattr("monitor.ssh_exec", lambda *a, **kw: "")
        monkeypatch.setattr("monitor.send_alert", lambda msg: alerts.append(msg))

        mem_info = {"avail_gb": 5, "total_gb": 64}
        running = [{"id": "m1", "backends": {}}]
        check_memory_protection(mem_info, running)
        assert len(alerts) == 1
        assert mem_protect_state["last_warning_time"] > 0

    def test_no_action_with_zero_mem_info(self):
        """内存信息为 0 时不执行任何操作"""
        mem_info = {"avail_gb": 0, "total_gb": 0}
        check_memory_protection(mem_info, [])
        assert mem_protect_state["last_action_time"] == 0


# ============ generate_model_config ============
class TestGenerateModelConfig:
    def test_vllm_backend_always_present(self):
        sm = {"name": "TestModel", "path": "test/model", "full_path": "/models/test/model"}
        cfg = generate_model_config(sm, 8010)
        assert "vllm" in cfg["backends"]
        assert cfg["backends"]["vllm"]["port"] == 8010
        assert cfg["default_backend"] == "vllm"

    def test_sglang_backend_for_standard_model(self):
        sm = {"name": "Qwen3-32B", "path": "qwen3-32b", "full_path": "/models/qwen3-32b"}
        cfg = generate_model_config(sm, 8010)
        assert "sglang" in cfg["backends"]
        assert cfg["backends"]["sglang"]["port"] == 8011

    def test_no_sglang_for_nvfp4_model(self):
        sm = {"name": "model-nvfp4", "path": "model-nvfp4", "full_path": "/models/model-nvfp4"}
        cfg = generate_model_config(sm, 8010)
        assert "sglang" not in cfg["backends"]
        assert "incompatible_backends" in cfg

    def test_llamacpp_backend_for_gguf_model(self):
        sm = {"name": "llama-7b.gguf", "path": "gguf/llama-7b.gguf", "full_path": "/models/gguf/llama-7b.gguf"}
        cfg = generate_model_config(sm, 8010)
        assert "llamacpp" in cfg["backends"]
        assert cfg["default_backend"] == "llamacpp"
        assert cfg["backends"]["llamacpp"]["port"] == 8110  # 8010 + 100

    def test_model_id_is_sanitized(self):
        sm = {"name": "My Model v2", "path": "my/model", "full_path": "/models/my/model"}
        cfg = generate_model_config(sm, 8010)
        assert cfg["id"] == "my-model-v2"

    def test_config_structure(self):
        sm = {"name": "TestModel", "path": "test", "full_path": "/models/test", "model_type": "transformers", "size": "10G"}
        cfg = generate_model_config(sm, 8020)
        assert cfg["name"] == "TestModel"
        assert cfg["model_path"] == "/models/test"
        assert "backends" in cfg
        assert "10G" in cfg["description"]

    def test_vllm_status_uses_http_code_not_body(self):
        """vLLM 的 /health 只回 200、正文为空，按正文 grep OK 会让运行中的模型永远显示 stopped。"""
        sm = {"name": "TestModel", "path": "test", "full_path": "/models/test"}
        status = generate_model_config(sm, 8010)["backends"]["vllm"]["status_cmd"]
        assert "http_code" in status and "= 200" in status
        assert "grep -q OK" not in status

    def test_sglang_mem_fraction_is_conservative(self):
        """SGLang 与常驻模型共享统一内存，0.70 会叠爆（GB10 121G 实测）。"""
        sm = {"name": "Qwen3-32B", "path": "qwen3-32b", "full_path": "/models/qwen3-32b"}
        launch = generate_model_config(sm, 8010)["backends"]["sglang"]["launch_cmd"]
        assert "--mem-fraction-static 0.40" in launch
        assert "0.70" not in launch

    def test_backends_share_network_mode_and_port(self):
        """两个后端都用 --network host，SGLang 直接监听自己的端口，避免 -p 映射与 host 网络混用。"""
        sm = {"name": "Qwen3-32B", "path": "qwen3-32b", "full_path": "/models/qwen3-32b"}
        backends = generate_model_config(sm, 8010)["backends"]
        for name in ("vllm", "sglang"):
            launch = backends[name]["launch_cmd"]
            assert "--network host" in launch, name
            assert " -p " not in launch, name
            assert f"--port {backends[name]['port']}" in launch, name


# ============ 多主机支持（amd395 等） ============
import ssh_utils  # noqa: E402
from monitor import build_collect_cmd, model_host, PRIMARY_HOST, _collect_host  # noqa: E402
from ssh_utils import load_hosts_config, primary_host_id  # noqa: E402


class TestMultiHost:
    def _amd_raw(self):
        gpu_json = json.dumps({
            "card0": {
                "Product Name": "AMD Radeon AI MAX+ 395",
                "Temperature (Sensor edge) (C)": "45.0",
                "GPU use (%)": "12",
                "Memory Activity use (%)": "5",
                "vram Used Memory (B)": "10737418240",
                "vram Total Memory (B)": "120259084288",
            }
        })
        proc_json = json.dumps({"pids": [{"pid": "1234", "name": "llama-server", "memory": "10240 MB"}]})
        return ("===HOSTNAME===\namd-box\n===GPU_JSON===\n" + gpu_json
                + "\n===GPU_PROC===\n" + proc_json + "\n===END===\n")

    def test_hosts_config_primary(self):
        hosts = load_hosts_config()
        assert primary_host_id() == "spark"
        assert any(h.get("id") == "amd395" for h in hosts)

    def test_build_collect_cmd_nvidia(self):
        assert "nvidia-smi" in build_collect_cmd("nvidia")

    def test_build_collect_cmd_amd(self):
        cmd = build_collect_cmd("amd")
        assert "rocm-smi" in cmd and "nvidia-smi" not in cmd

    def test_build_collect_cmd_none(self):
        cmd = build_collect_cmd("none")
        assert "nvidia-smi" not in cmd and "rocm-smi" not in cmd

    def test_parse_raw_amd_gpu(self):
        result = parse_raw(self._amd_raw())
        g = result["gpu"]
        assert g["name"] == "AMD Radeon AI MAX+ 395"
        assert g["temp"] == 45.0
        assert g["util"] == 12
        assert g["mem_used"].startswith("10.0")
        assert result["gpu_procs"][0]["name"] == "llama-server"

    def test_parse_raw_amd_gpu_real_rocm_keys(self):
        """真实 rocm-smi --showmeminfo vram --json 用的是 'VRAM Total Used Memory (B)'
        / 'VRAM Total Memory (B)' 键名（非测试里的 'vram Used Memory'），采集层须能解析出已用显存。"""
        gpu_json = json.dumps({
            "card0": {
                "Product Name": "AMD Radeon AI MAX+ 395",
                "Temperature (Sensor edge) (C)": "47.0",
                "GPU use (%)": "35",
                "Memory Activity (%)": "20",
                "VRAM Total Memory (B)": "51474051072",       # 47.98 GiB
                "VRAM Total Used Memory (B)": "42949672960",  # 40 GiB
            }
        })
        raw = ("===HOSTNAME===\namd-box\n===GPU_JSON===\n" + gpu_json
               + "\n===GPU_PROC===\n" + json.dumps({"pids": []}) + "\n===END===\n")
        g = parse_raw(raw)["gpu"]
        assert g["name"] == "AMD Radeon AI MAX+ 395"
        assert g["mem_used"].startswith("40.0"), g["mem_used"]   # 真实键名曾解析为 N/A
        assert g["mem_total"].startswith("47.9"), g["mem_total"]

    def test_parse_raw_amd_missing_rocm(self):
        # rocm-smi 缺失时输出为空，GPU 保持默认占位且不抛异常
        result = parse_raw("===GPU_JSON===\n\n===GPU_PROC===\nnone\n===END===\n")
        assert "gpu" in result

    def test_model_host_defaults_primary(self):
        assert model_host({"id": "x"}) == PRIMARY_HOST
        assert model_host({"id": "x", "host": "amd395"}) == "amd395"

    def test_generate_model_config_amd_llamacpp(self):
        sm = {"name": "Qwen3-8B-GGUF", "path": "q8.gguf", "full_path": "/models/q8.gguf",
              "size": "8G", "model_type": "gguf"}
        cfg = generate_model_config(sm, 8010, host_id="amd395")
        assert cfg["host"] == "amd395"
        assert cfg["default_backend"] == "llamacpp"
        assert "vllm" not in cfg["backends"]
        # 使用 amd395 主机配置的 llama.cpp 路径
        assert "/home/amd395/llama.cpp" in cfg["backends"]["llamacpp"]["launch_cmd"]

    def test_generate_model_config_nvidia_unchanged(self):
        sm = {"name": "Qwen3-8B", "path": "Qwen3-8B", "full_path": "/models/Qwen3-8B",
              "size": "16G", "model_type": ""}
        cfg = generate_model_config(sm, 8010)
        assert cfg["host"] == PRIMARY_HOST
        assert "vllm" in cfg["backends"] and "sglang" in cfg["backends"]


class TestCollectHost:
    """_collect_host 返回结构契约：必须含 id（/api/status 的 hosts 映射依赖）"""

    HOST = {"id": "spark", "name": "测试主机", "gpu": "none"}

    def test_collect_host_success_has_id(self, monkeypatch):
        monkeypatch.setattr("monitor.exec_on", lambda *a, **kw: "===HOSTNAME===\nh1\n===END===\n")
        result = _collect_host(self.HOST)
        assert result["id"] == "spark"
        assert result["host"] == "spark"
        assert result["host_name"] == "测试主机"
        assert result["is_primary"] is True

    def test_collect_host_error_has_id(self, monkeypatch):
        def boom(*a, **kw):
            raise ConnectionError("SSH 连接失败")
        monkeypatch.setattr("monitor.exec_on", boom)
        monkeypatch.setattr("monitor._handle_ssh_error", lambda *a, **kw: None)
        result = _collect_host(self.HOST)
        assert result["id"] == "spark"
        assert result["status"] == "error"
        assert "SSH" in result["error"]


class TestCircuitBreaker:
    """熔断器半开语义：冷却结束后计数应从零重新累计"""

    def test_half_open_resets_counter(self, monkeypatch):
        class FakeTime:
            def time(self):
                return time.time()

            def sleep(self, s):
                pass  # 跳过真实退避等待

        monkeypatch.setattr(ssh_utils, "time", FakeTime())
        monkeypatch.setattr(ssh_utils, "ssh_client", None)

        calls = []

        class FakeClient:
            def set_missing_host_key_policy(self, policy):
                pass

            def connect(self, **kw):
                calls.append(1)
                raise OSError("unreachable")

            def close(self):
                pass

        monkeypatch.setattr(ssh_utils.paramiko, "SSHClient", FakeClient)

        # 模拟熔断计数已超阈值但冷却期已过 → 半开
        ssh_utils.ssh_state["consecutive_failures"] = ssh_utils.SSH_CIRCUIT_THRESHOLD
        ssh_utils.ssh_state["circuit_open_until"] = 0

        with pytest.raises(ConnectionError):
            ssh_utils.get_ssh_client()

        # 计数应从 0 重新累计（一次调用失败 = 1），而非在旧值上累加
        assert ssh_utils.ssh_state["consecutive_failures"] == 1

    def test_paramiko_logging_silenced(self):
        # 服务器宕机时 paramiko 内部 traceback 不得刷爆 stderr
       assert logging.getLogger("paramiko").level == logging.CRITICAL
# ============ Phase 2 新增函数单元测试 ============
# 覆盖交接文档 §2.3 列出的缺口：_safe_json_loads / load_models_config mtime 缓存 /
# _build_slim_models / _detect_backend_status / _check_launch_safety /
# _auto_add_discovered / _auto_remove_missing
import model_config  # noqa: E402
from monitor import (  # noqa: E402
    _build_slim_models,
    _detect_backend_status,
    _check_launch_safety,
    _auto_add_discovered,
    _auto_remove_missing,
)


class TestSafeJsonLoads:
    def test_invalid_json_returns_default(self):
        assert model_config._safe_json_loads("not json", {"x": 1}) == {"x": 1}

    def test_empty_string_returns_default(self):
        assert model_config._safe_json_loads("", {}) == {}

    def test_none_input_returns_default(self):
        # None is falsy -> returns default
        assert model_config._safe_json_loads(None, "def") == "def"

    def test_valid_json_parsed(self):
        assert model_config._safe_json_loads('{"a": 1}') == {"a": 1}

    def test_default_none_falls_back_to_empty_dict(self):
        # default omitted -> {} when falsy text
        assert model_config._safe_json_loads("") == {}


class TestModelsConfigMtimeCache:
    """高优先级：mtime 缓存须在配置变更后重读，save 后须失效。"""

    def _write(self, path, models):
        path.write_text(json.dumps({"models": models}, ensure_ascii=False), encoding="utf-8")

    def test_mtime_cache_hits_when_unchanged(self, tmp_path, monkeypatch):
        cfg = tmp_path / "models.json"
        self._write(cfg, [{"id": "a"}])
        monkeypatch.setattr(model_config, "MODELS_CONFIG", str(cfg))
        model_config.invalidate_models_cache()
        first = model_config.load_models_config()
        # 不改文件 -> 再次读取应命中缓存（同一对象）
        second = model_config.load_models_config()
        assert first is second
        assert second == [{"id": "a"}]

    def test_mtime_change_reloads(self, tmp_path, monkeypatch):
        cfg = tmp_path / "models.json"
        self._write(cfg, [{"id": "a"}])
        monkeypatch.setattr(model_config, "MODELS_CONFIG", str(cfg))
        model_config.invalidate_models_cache()
        assert model_config.load_models_config() == [{"id": "a"}]
        # 改写文件内容（mtime 变）-> 必须重新读取
        import time as _t
        self._write(cfg, [{"id": "b"}])
        # 部分文件系统 mtime 精度为秒；强制推进 mtime 以稳定跨平台
        os.utime(str(cfg), (_t.time() + 2, _t.time() + 2))
        got = model_config.load_models_config()
        assert got == [{"id": "b"}]

    def test_save_invalidates_cache(self, tmp_path, monkeypatch):
        cfg = tmp_path / "models.json"
        self._write(cfg, [{"id": "a"}])
        monkeypatch.setattr(model_config, "MODELS_CONFIG", str(cfg))
        model_config.invalidate_models_cache()
        assert model_config.load_models_config() == [{"id": "a"}]
        # save 后缓存应失效，下次读取返回新内容
        model_config.save_models_config([{"id": "b"}], models_base_dir="/x")
        assert model_config.load_models_config() == [{"id": "b"}]

    def test_missing_file_returns_empty(self, tmp_path, monkeypatch):
        monkeypatch.setattr(model_config, "MODELS_CONFIG", str(tmp_path / "nope.json"))
        model_config.invalidate_models_cache()
        assert model_config.load_models_config() == []

    def test_corrupt_file_falls_back_to_bak(self, tmp_path, monkeypatch):
        cfg = tmp_path / "models.json"
        bak = tmp_path / "models.json.bak"
        bak.write_text(json.dumps({"models": [{"id": "recovered"}]}), encoding="utf-8")
        cfg.write_text("{NOT VALID JSON", encoding="utf-8")  # 损坏
        monkeypatch.setattr(model_config, "MODELS_CONFIG", str(cfg))
        model_config.invalidate_models_cache()
        assert model_config.load_models_config() == [{"id": "recovered"}]


class TestBuildSlimModels:
    def test_strips_stop_cmd_and_slims_backends(self):
        models = [{
            "id": "m1", "name": "M1", "stop_cmd": "secret-docker-rm",
            "backends": {
                "vllm": {"port": 8001, "container_name": "c1", "launch_cmd": "L", "stop_cmd": "S"},
                "sglang": {"port": 8002, "container_name": "c2"},
            },
        }]
        slim = _build_slim_models(models)
        # 顶层 stop_cmd 不被裁剪（函数只精简 backends 内层），各 backend 的 stop_cmd/launch_cmd 被剔除
        assert slim[0]["stop_cmd"] == "secret-docker-rm"
        assert set(slim[0]["backends"]["vllm"].keys()) == {"port", "container_name"}
        assert "stop_cmd" not in slim[0]["backends"]["vllm"]
        assert "launch_cmd" not in slim[0]["backends"]["vllm"]
        assert slim[0]["backends"]["vllm"] == {"port": 8001, "container_name": "c1"}
        assert set(slim[0]["backends"]["sglang"].keys()) == {"port", "container_name"}
        assert slim[0]["backends"]["sglang"] == {"port": 8002, "container_name": "c2"}

    def test_does_not_mutate_input(self):
        models = [{
            "id": "m1", "backends": {"vllm": {"port": 9, "container_name": "c", "stop_cmd": "S"}},
        }]
        original = json.dumps(models, sort_keys=True)
        _ = _build_slim_models(models)
        assert json.dumps(models, sort_keys=True) == original  # 原 dict 未被改动

    def test_model_without_backends_kept(self):
        models = [{"id": "plain"}]
        slim = _build_slim_models(models)
        assert slim == [{"id": "plain"}]


class TestDetectBackendStatus:
    def _model(self, backends):
        return {"id": "m", "backends": backends}

    def test_container_backend_running(self):
        m = self._model({"vllm": {"port": 8001, "container_name": "cv"}})
        containers = [{"name": "cv"}]
        apis = [{"port": "8001"}]
        bstat, bload, status, active = _detect_backend_status(m, containers, apis, [])
        assert bstat == {"vllm": True}
        assert bload == {"vllm": False}
        assert status == "running" and active == "vllm"

    def test_container_loading(self):
        # 容器在跑但 API 还没起 -> loading
        m = self._model({"vllm": {"port": 8001, "container_name": "cv"}})
        bstat, bload, status, active = _detect_backend_status(m, [{"name": "cv"}], [], [])
        assert bstat == {"vllm": False} and bload == {"vllm": True}
        assert status == "loading" and active == "vllm"

    def test_stopped(self):
        m = self._model({"vllm": {"port": 8001, "container_name": "cv"}})
        bstat, bload, status, active = _detect_backend_status(m, [], [], [])
        assert status == "stopped" and active is None

    def test_llamacpp_proc_based(self):
        # llamacpp/ds4 不依赖容器名，按进程端口 + API 判定
        m = self._model({"llamacpp": {"port": 8088, "container_name": ""}})
        procs = [{"port": "8088"}]
        apis = [{"port": "8088"}]
        bstat, bload, status, active = _detect_backend_status(m, [], apis, procs)
        assert bstat == {"llamacpp": True} and status == "running"

    def test_no_port_means_stopped(self):
        m = self._model({"vllm": {"port": None, "container_name": "x"}})
        bstat, bload, status, _ = _detect_backend_status(m, [{"name": "x"}], [], [])
        assert bstat == {"vllm": False} and bload == {"vllm": False} and status == "stopped"


class TestCheckLaunchSafety:
    def _model(self, desc):
        return {"id": "m", "description": desc}

    def test_small_model_ok_on_enough_mem(self, monkeypatch):
        monkeypatch.setattr("monitor.exec_on", lambda *a, **kw: "64 30")
        ok, err = _check_launch_safety("spark", self._model("8G"), "nvidia")
        assert ok is True and err == ""

    def test_blocks_when_low_memory(self, monkeypatch):
        monkeypatch.setattr("monitor.exec_on", lambda *a, **kw: "64 5")
        ok, err = _check_launch_safety("spark", self._model("8G"), "nvidia")
        assert ok is False and "10GB" in err

    def test_large_model_protection(self, monkeypatch):
        # 70G 模型需 70+15=85GB，仅给 80 -> 拦截
        monkeypatch.setattr("monitor.exec_on", lambda *a, **kw: "128 80")
        ok, err = _check_launch_safety("spark", self._model("70G"), "nvidia")
        assert ok is False and "大模型保护" in err and "85GB" in err

    def test_gpu_vram_over_90pct_blocks(self, monkeypatch):
        def fake(host, cmd, timeout=5):
            if "free -g" in cmd:
                return "128 100"
            return "46000,50000"  # nvidia-smi csv,noheader,nounits -> used,total MiB (92%)
        monkeypatch.setattr("monitor.exec_on", fake)
        ok, err = _check_launch_safety("spark", self._model("8G"), "nvidia")
        assert ok is False and "GPU显存" in err

    def test_gpu_na_or_zero_total_does_not_block(self, monkeypatch):
        def fake(host, cmd, timeout=5):
            if "free -g" in cmd:
                return "128 100"
            return "[N/A]"
        monkeypatch.setattr("monitor.exec_on", fake)
        ok, _ = _check_launch_safety("spark", self._model("8G"), "nvidia")
        assert ok is True

    def test_amd_uses_rocm_not_nvidia(self, monkeypatch):
        called = {"nvidia": False, "rocm": False}
        def fake(host, cmd, timeout=5):
            if "nvidia-smi" in cmd:
                called["nvidia"] = True
            if "rocm-smi" in cmd:
                called["rocm"] = True
                return json.dumps({"card0": {
                    "VRAM Total Memory (B)": "120259084288",
                    "VRAM Total Used Memory (B)": "10737418240",
                }})
            return "128 100"
        monkeypatch.setattr("monitor.exec_on", fake)
        ok, _ = _check_launch_safety("amd395", self._model("8G"), "amd")
        assert ok is True and called["rocm"] is True and called["nvidia"] is False

    def test_amd_vram_over_90pct_blocks(self, monkeypatch):
        def fake(host, cmd, timeout=5):
            if "free -g" in cmd:
                return "128 100"
            return json.dumps({"card0": {
                "VRAM Total Memory (B)": "120259084288",
                "VRAM Total Used Memory (B)": "115000000000",  # >90%
            }})
        monkeypatch.setattr("monitor.exec_on", fake)
        ok, err = _check_launch_safety("amd395", self._model("8G"), "amd")
        assert ok is False and "GPU显存" in err

    def test_none_skips_gpu_check(self, monkeypatch):
        called = {"gpu": False}
        def fake(host, cmd, timeout=5):
            if "nvidia-smi" in cmd or "rocm-smi" in cmd:
                called["gpu"] = True
            return "128 100"
        monkeypatch.setattr("monitor.exec_on", fake)
        ok, _ = _check_launch_safety("amd395", self._model("8G"), "none")
        assert ok is True and called["gpu"] is False


class TestAutoRemoveMissing:
    def test_removes_missing_in_managed_dir(self):
        cfg = [
            {"id": "a", "model_path": "/models/a"},            # 在管理目录且仍存在
            {"id": "gone", "model_path": "/models/gone"},       # 在管理目录但已不存在
            {"id": "ext", "model_path": "/data/external"},      # 管理目录外 -> 保留
        ]
        server_paths = {"/models/a", "/data/external"}
        result, changed = _auto_remove_missing(cfg, server_paths, "/home/u/models")
        ids = {m["id"] for m in result}
        assert "gone" not in ids and ids == {"a", "ext"}
        assert changed is True

    def test_no_change_when_all_present(self):
        cfg = [{"id": "a", "model_path": "/models/a"}]
        result, changed = _auto_remove_missing(cfg, {"/models/a"}, "/home/u/models")
        assert changed is False and result == cfg


class TestAutoAddDiscovered:
    def _sm(self, name="newm", path="newm"):
        return {"name": name, "path": path, "full_path": f"/models/{path}",
                "size": "20G", "model_type": "transformers"}

    def test_adds_new_model(self):
        existing = [{"id": "old", "model_path": "/models/old",
                     "backends": {"vllm": {"port": 8010}}}]
        config_paths = {"/models/old": existing[0]}
        sm = self._sm()
        result, paths, changed = _auto_add_discovered(list(existing), [sm], dict(config_paths), "spark")
        ids = {m["id"] for m in result}
        assert len(result) == 2 and "old" in ids
        assert changed is True
        # 新模型登记进 config_paths
        assert "/models/newm" in paths

    def test_skips_already_configured(self):
        existing = [{"id": "newm", "model_path": "/models/newm",
                     "backends": {"vllm": {"port": 8010}}}]
        config_paths = {"/models/newm": existing[0]}
        sm = self._sm()
        result, _, changed = _auto_add_discovered(list(existing), [sm], dict(config_paths), "spark")
        assert len(result) == 1 and changed is False

    def test_updates_discovered_description(self):
        # 已配置但描述含"自动发现" -> 容量/类型更新应触发 changed
        existing = [{"id": "newm", "model_path": "/models/newm",
                     "description": "自动发现 · old · 10G",
                     "backends": {"vllm": {"port": 8010}}}]
        config_paths = {"/models/newm": existing[0]}
        sm = {"name": "newm", "path": "newm", "full_path": "/models/newm",
              "size": "20G", "model_type": "transformers"}
        result, _, changed = _auto_add_discovered(list(existing), [sm], dict(config_paths), "spark")
        assert changed is True
        assert "20G" in result[0]["description"]


class TestParseSwitchBody:
    """engine_switcher /api/engines/switch 的 POST body 解析：非法 JSON 不得抛异常。"""

    def test_valid_body_returns_engine_id(self):
        from engine_switcher import parse_switch_body
        engine_id, err = parse_switch_body(b'{"engine_id": "m1:vllm"}')
        assert err is None and engine_id == "m1:vllm"

    def test_invalid_json_returns_error(self):
        from engine_switcher import parse_switch_body
        engine_id, err = parse_switch_body(b"NOT JSON{{{")
        assert engine_id is None and err

    def test_empty_body_returns_error(self):
        from engine_switcher import parse_switch_body
        engine_id, err = parse_switch_body(b"")
        assert engine_id is None and err

    def test_missing_engine_id_returns_error(self):
        from engine_switcher import parse_switch_body
        engine_id, err = parse_switch_body(b'{"foo": 1}')
        assert engine_id is None and "engine_id" in err

    def test_non_dict_json_returns_error(self):
        from engine_switcher import parse_switch_body
        engine_id, err = parse_switch_body(b'[1, 2]')
        assert engine_id is None and err


# ============ _stop_other_models_on_host ============
from monitor import _stop_other_models_on_host, _build_dashboard_fallback, _launch_model  # noqa: E402


class TestStopOtherModelsOnHost:
    """启动/切换前停其他模型：docker ps 的 Go 模板必须是单花括号。

    回归 v2.1 遗留 bug：命令曾写成普通字符串 "{{{{.Names}}}}"，四重花括号对
    docker 是非法 Go 模板，解析报错且 stderr 被 2>/dev/null 丢弃 →
    running_containers 恒为空集 → Docker 后端的"停其他模型"永远跳过。
    单测 mock exec_on 时表现为代码全绿但线上不停容器，故钉死命令字符串本身。
    """

    @staticmethod
    def _models():
        return [
            {"id": "m1", "host": "spark", "backends": {
                "vllm": {"container_name": "c-m1", "stop_cmd": "docker stop c-m1"}}},
            {"id": "m2", "host": "spark", "backends": {
                "vllm": {"container_name": "c-m2", "stop_cmd": "docker stop c-m2"}}},
            # 无 container_name 的后端（llamacpp 等）走 stop_cmd 直接停，且只限本主机
            {"id": "m3", "host": "amd395", "backends": {
                "llamacpp": {"stop_cmd": "pkill -f m3"}}},
        ]

    def test_docker_ps_template_single_braces(self, monkeypatch):
        cmds = []

        def fake(host, cmd, timeout=5):
            cmds.append(cmd)
            return ""

        monkeypatch.setattr("monitor.exec_on", fake)
        _stop_other_models_on_host(self._models(), "m1", "spark", {}, "vllm")
        ps_cmds = [c for c in cmds if "docker ps" in c]
        assert ps_cmds, "应先 docker ps 拿运行中容器列表"
        for c in ps_cmds:
            assert "{{{{" not in c, f"四重花括号是非法 Go 模板，docker 必解析失败: {c}"
            assert "{{.Names}}" in c, f"Go 模板应为单花括号 {{{{.Names}}}}: {c}"

    def test_stops_running_container_of_other_model(self, monkeypatch):
        stopped = []

        def fake(host, cmd, timeout=5):
            if "docker ps" in cmd:
                return "c-m2\nunrelated-daemon"
            if cmd.startswith("docker stop"):
                stopped.append(cmd)
            return ""

        monkeypatch.setattr("monitor.exec_on", fake)
        ok = _stop_other_models_on_host(self._models(), "m1", "spark", {}, "vllm")
        assert stopped == ["docker stop c-m2"]
        assert ok is True

    def test_other_host_model_not_touched(self, monkeypatch):
        stopped = []

        def fake(host, cmd, timeout=5):
            if "docker ps" in cmd:
                return "c-m1"
            stopped.append(cmd)
            return ""

        monkeypatch.setattr("monitor.exec_on", fake)
        ok = _stop_other_models_on_host(self._models(), "m1", "spark", {}, "vllm")
        # m2 未运行、m3 属另一主机、m1 是目标自身：除 docker ps 外不应有任何停止命令
        assert stopped == []
        assert ok is False

    def test_stops_other_backend_of_target_model(self, monkeypatch):
        stopped = []

        def fake(host, cmd, timeout=5):
            if "docker ps" in cmd:
                return "c-m1-sglang"
            if cmd.startswith("docker stop"):
                stopped.append(cmd)
            return ""

        monkeypatch.setattr("monitor.exec_on", fake)
        backends = {
            "vllm": {"container_name": "c-m1-vllm", "stop_cmd": "docker stop c-m1-vllm"},
            "sglang": {"container_name": "c-m1-sglang", "stop_cmd": "docker stop c-m1-sglang"},
        }
        ok = _stop_other_models_on_host(self._models(), "m1", "spark", backends, "vllm")
        assert stopped == ["docker stop c-m1-sglang"]
        assert ok is True

    def test_launch_rejects_incompatible_backend(self, monkeypatch):
        """前端只置灰不兼容后端，直接调 API 不能真的拉起一个必失败的容器。"""
        model = {
            "id": "ink", "host": "spark", "default_backend": "vllm",
            "incompatible_backends": {"vllm": "引擎不支持该架构"},
            "backends": {"vllm": {"launch_cmd": "docker run -d x", "stop_cmd": "true"}},
        }
        ran = []
        monkeypatch.setattr("monitor.load_models_config", lambda: [model])
        monkeypatch.setattr("monitor.exec_on", lambda *a, **k: ran.append(a))
        res = _launch_model("ink", "vllm")
        assert res["success"] is False
        assert "引擎不支持该架构" in res["error"]
        assert ran == []


class TestDashboardFallback:
    """templates/dashboard.html 缺失时的降级页必须整页完整。

    回归：except 分支四行字符串曾是四条独立语句（漏了括号隐式拼接），
    DASHBOARD_HTML 只拿到第一行残缺 HTML，服务能起但面板是坏页。
    """

    def test_fallback_page_is_complete(self):
        html = _build_dashboard_fallback()
        assert html.startswith("<!DOCTYPE html>")
        assert "<title>Spark Monitor</title>" in html
        assert "面板模板缺失" in html
        assert "templates/dashboard.html" in html
        assert html.rstrip().endswith("</html>")
        # 四段全部拼上：任一段缺失即说明又被写成了独立语句
        assert html.count("<h2>") == 1 and html.count("<p>") == 1

    def test_missing_template_uses_fallback(self, monkeypatch):
        import builtins
        import importlib
        import monitor as monitor_mod

        real_open = builtins.open

        def fake_open(file, *a, **kw):
            # 仅模拟模板读取失败，其余文件正常放行
            if str(file).endswith("dashboard.html"):
                raise FileNotFoundError("simulated missing template")
            return real_open(file, *a, **kw)

        monkeypatch.setattr(builtins, "open", fake_open)
        mod = importlib.reload(monitor_mod)
        try:
            assert mod.DASHBOARD_HTML.startswith("<!DOCTYPE html>")
            assert "面板模板缺失" in mod.DASHBOARD_HTML
            assert mod.DASHBOARD_HTML.rstrip().endswith("</html>")
        finally:
            monkeypatch.undo()  # 先还原 open，再 reload 读回真实模板
            importlib.reload(monitor_mod)


# ============ HTTP 层路由契约（harness） ============
import io as _io
import monitor as monitor_mod  # noqa: E402
import engine_switcher as engine_mod  # noqa: E402


def _mk_monitor_handler(path):
    """构造免网络的 MonitorHandler 实例（跳过 __init__/socket），注入捕获桩"""
    h = monitor_mod.MonitorHandler.__new__(monitor_mod.MonitorHandler)
    h.path = path
    h.headers = {}
    h.captured = {"json": [], "404": 0}
    h._json_response = lambda data, ensure_ascii=False: h.captured["json"].append(data)
    h.send_response = lambda code, *a, **k: h.captured.__setitem__("404", code) if code != 200 else None
    h.end_headers = lambda: None
    return h


def _mk_engine_handler(path):
    """构造免网络的 EngineHandler 实例，注入捕获桩与 BytesIO 响应体"""
    h = engine_mod.EngineHandler.__new__(engine_mod.EngineHandler)
    h.path = path
    h.headers = {"Content-Length": "0"}
    h.wfile = _io.BytesIO()
    h.sent_headers = []
    h._set_headers = (lambda content_type="application/json", _h=h:
                      _h.sent_headers.append(content_type))
    return h


class TestMonitorApiRouteContract:
    """GET/POST 路由到处理函数的 wiring 钉死——改路由或改名字必须有意识同步"""

    def test_get_status_returns_cache_payload(self):
        h = _mk_monitor_handler("/api/status")
        h.do_GET()
        payload = h.captured["json"][0]
        for key in ("data", "status", "last_collect_at", "hosts", "ssh"):
            assert key in payload, f"/api/status 缺字段 {key}"

    def test_get_models_returns_slim_list_and_active(self):
        h = _mk_monitor_handler("/api/models")
        h.do_GET()
        payload = h.captured["json"][0]
        assert set(payload) >= {"models", "active_model", "last_update", "memory"}

    def test_get_litellm_returns_state_copy(self):
        h = _mk_monitor_handler("/api/litellm")
        h.do_GET()
        assert isinstance(h.captured["json"][0], dict)

    def test_get_unknown_path_404(self):
        h = _mk_monitor_handler("/api/nope")
        h.do_GET()
        assert h.captured["404"] == 404

    def test_get_service_log_route_passes_service_id(self, monkeypatch):
        got = {}
        monkeypatch.setattr(monitor_mod, "get_service_log", lambda svc: got.setdefault("svc", svc) or {"ok": True})
        h = _mk_monitor_handler("/api/service/litellm/log")
        h.do_GET()
        assert got["svc"] == "litellm"

    def _post(self, path, monkeypatch, handler_name):
        calls = []
        method = getattr(monitor_mod, handler_name, None)
        if method is None:
            return None
        monkeypatch.setattr(monitor_mod, handler_name,
                            lambda mid, **kw: calls.append((mid, kw)) or {"success": True})
        h = _mk_monitor_handler(path)
        h._read_body = lambda: {"backend": "vllm"}
        h.do_POST()
        return calls

    def test_post_start_stop_switch_wiring(self, monkeypatch):
        # start / switch 接收 backend；stop 不按 backend（面板语义为停整个模型）
        calls_start = self._post("/api/models/m1/start", monkeypatch, "start_model")
        calls_switch = self._post("/api/models/m1/switch", monkeypatch, "switch_model")
        assert calls_start == [("m1", {"backend": "vllm"})]
        assert calls_switch == [("m1", {"backend": "vllm"})]

        calls_stop = []
        monkeypatch.setattr(monitor_mod, "stop_model",
                            lambda mid: calls_stop.append(mid) or {"success": True})
        h = _mk_monitor_handler("/api/models/m1/stop")
        h._read_body = lambda: {}
        h.do_POST()
        assert calls_stop == ["m1"]

    def test_post_test_route_passes_prompt_and_model(self, monkeypatch):
        calls = {}
        monkeypatch.setattr(monitor_mod, "test_inference",
                            lambda prompt, model=None, max_tokens=100: calls.update(
                                prompt=prompt, model=model, max_tokens=max_tokens) or {"ok": 1})
        h = _mk_monitor_handler("/api/test")
        h._read_body = lambda: {"prompt": "hi", "model": "m1"}
        h.do_POST()
        assert calls == {"prompt": "hi", "model": "m1", "max_tokens": 100}

    def test_post_unknown_service_restart_reports_error(self):
        h = _mk_monitor_handler("/api/service/whoami/restart")
        h._read_body = lambda: {}
        h.do_POST()
        result = h.captured["json"][0]
        assert result["success"] is False and "Unknown service" in result["error"]

    def test_post_unknown_path_404(self):
        h = _mk_monitor_handler("/api/nope")
        h._read_body = lambda: {}
        h.do_POST()
        assert h.captured["404"] == 404


class TestEngineApiRouteContract:
    """engine_switcher GET/POST 路由 wiring"""

    def test_get_engines_lists_state_and_active(self):
        h = _mk_engine_handler("/api/engines")
        with engine_mod.state_lock:
            old = (engine_mod.engines_state["engines"], engine_mod.engines_state["active_engine"])
            engine_mod.engines_state["engines"] = [{"id": "t:vllm"}]
            engine_mod.engines_state["active_engine"] = "t:vllm"
        try:
            h.do_GET()
        finally:
            with engine_mod.state_lock:
                engine_mod.engines_state["engines"], engine_mod.engines_state["active_engine"] = old
        body = h.wfile.getvalue().decode("utf-8")
        assert h.sent_headers, "/api/engines 应先 set headers"
        assert "t:vllm" in body

    def test_post_switch_routes_engine_id(self, monkeypatch):
        got = {}
        monkeypatch.setattr(engine_mod, "switch_engine",
                            lambda eid: got.setdefault("id", eid) or {"success": True})
        h = _mk_engine_handler("/api/engines/switch")
        payload = '{"engine_id":"t:vllm"}'
        h.headers = {"Content-Length": str(len(payload))}
        h.rfile = _io.BytesIO(payload.encode("utf-8"))
        h.do_POST()
        body = h.wfile.getvalue().decode("utf-8")
        assert got["id"] == "t:vllm"
        assert "t:vllm" in body, "switch 应把 engine_id 回显在响应体"

    def test_post_start_unknown_engine_reports_not_found(self):
        h = _mk_engine_handler("/api/engines/nonexistent/start")
        h.headers = {"Content-Length": "0"}
        h.rfile = _io.BytesIO(b"")
        h.do_POST()
        result = __import__("json").loads(h.wfile.getvalue().decode("utf-8"))
        assert result["success"] is False and "not found" in result.get("error", "")

    def test_post_stop_unknown_engine_reports_not_found(self):
        h = _mk_engine_handler("/api/engines/nonexistent/stop")
        h.headers = {"Content-Length": "0"}
        h.rfile = _io.BytesIO(b"")
        h.do_POST()
        result = __import__("json").loads(h.wfile.getvalue().decode("utf-8"))
        assert result["success"] is False and "not found" in result.get("error", "")


# ============ 配置不变量（spec harness） ============
class TestConfigInvariants:
    """config/*.json 的结构契约——面板与远端控制平面共用的单一事实来源"""

    def _load(self, name):
        import json as _json
        import os as _os
        with open(_os.path.join(_os.path.dirname(__file__), "config", name), encoding="utf-8") as f:
            return _json.load(f)

    def test_models_registry_shape(self):
        models = self._load("models.json")["models"]
        ids = [m["id"] for m in models]
        assert len(ids) == len(set(ids)), "模型 id 必须唯一"
        for m in models:
            assert m.get("backends"), m["id"] + " 应至少有一个后端"
            assert m.get("default_backend") in m["backends"], m["id"] + " default_backend 必须在 backends 中"
            for bn, cfg in m["backends"].items():
                assert isinstance(cfg.get("port"), int), f"{m['id']}/{bn} 缺 port"
                for k in ("launch_cmd", "stop_cmd", "status_cmd"):
                    assert isinstance(cfg.get(k), str) and cfg[k].strip(), f"{m['id']}/{bn} 缺 {k}"
                assert cfg.get("launch_cmd", "").startswith("docker run") == (bn in ("vllm", "sglang")), \
                    f"{m['id']}/{bn} launch_cmd 形态与后端类型不符"

    def test_models_context_limit_present(self):
        """MODEL_DEPLOYMENT_RULES 铁律：禁止默认上下文长度"""
        models = self._load("models.json")["models"]
        for m in models:
            for bn, cfg in m["backends"].items():
                cmd = cfg.get("launch_cmd", "")
                assert any(flag in cmd for flag in ("--max-model-len", "--context-length", "--ctx-size", "--ctx ")), \
                    f"{m['id']}/{bn} launch_cmd 必须显式设置上下文长度"

    def test_models_ports_unique(self):
        models = self._load("models.json")["models"]
        ports = [cfg.get("port") for m in models for cfg in m["backends"].values()]
        assert None not in ports
        assert len(ports) == len(set(ports)), "后端端口不得冲突: " + repr(sorted(ports))

    def test_docker_backends_have_container_name(self):
        models = self._load("models.json")["models"]
        for m in models:
            for bn, cfg in m["backends"].items():
                if bn in ("vllm", "sglang"):
                    assert cfg.get("container_name"), f"{m['id']}/{bn} 容器后端必须显式命名"

    def test_hosts_registry_shape(self):
        data = self._load("hosts.json")
        hosts = data["hosts"]
        ids = [h.get("id") for h in hosts]
        assert len(ids) == len(set(ids)), "host id 必须唯一"
        primaries = [h for h in hosts if h.get("primary")]
        assert len(primaries) == 1, "必须有且仅有一个 primary 主机"
        for h in hosts:
            assert h.get("gpu") in ("nvidia", "amd", "none"), h["id"] + " gpu 字段非法"
            assert h.get("credential_env"), h["id"] + " 缺 credential_env"
            assert isinstance(h.get("enabled", False), bool)



# ============ 指标历史（趋势） ============
class TestMetricHistory:
    """趋势历史：单位解析 / 采样提取 / 降采样 / 环形缓冲 / /api/history 端点。

    复刻自 Grafana / Datadog 类监控产品最核心的能力（历史时间序列）——
    商业监控普遍把「历史保留」当收费档，本地工具默认给 60 分钟。
    """

    def test_mem_to_mb_units(self):
        assert monitor_mod._mem_to_mb("54123MiB") == 54123
        assert monitor_mod._mem_to_mb("12.3GB") == pytest.approx(12.3 * 1024)
        assert monitor_mod._mem_to_mb("512K") == pytest.approx(0.5)
        assert monitor_mod._mem_to_mb("1024") == 1024
        assert monitor_mod._mem_to_mb(2048) == 2048
        assert monitor_mod._mem_to_mb("N/A") is None
        assert monitor_mod._mem_to_mb("共享") is None
        assert monitor_mod._mem_to_mb("") is None
        assert monitor_mod._mem_to_mb(None) is None

    def test_history_sample_nvidia(self):
        parsed = {
            "gpu": {"name": "NVIDIA GB10", "util": 42.0, "temp": 55.0,
                     "mem_used": "60000MiB", "mem_total": "122072MiB"},
            "mem": {"percent": 63.5},
            "load": [1.5, 1.2, 1.0],
        }
        s = monitor_mod._history_sample(parsed)
        assert s["gpu_util"] == 42.0
        assert s["gpu_temp"] == 55.0
        assert s["gpu_mem_pct"] == pytest.approx(60000 / 122072 * 100, abs=0.1)
        assert s["mem_pct"] == 63.5
        assert s["load1"] == 1.5

    def test_history_sample_amd_gb_strings(self):
        parsed = {"gpu": {"name": "AMD GPU", "util": 10, "temp": 40,
                           "mem_used": "60.0GB", "mem_total": "120.0GB"},
                  "mem": {}, "load": []}
        s = monitor_mod._history_sample(parsed)
        assert s["gpu_mem_pct"] == pytest.approx(50.0)
        assert s["mem_pct"] is None
        assert s["load1"] is None

    def test_history_sample_no_gpu_all_none(self):
        parsed = {"gpu": {"name": "N/A", "util": 0, "temp": 0,
                           "mem_used": "N/A", "mem_total": "N/A"},
                  "mem": {"percent": 10}, "load": [0.1]}
        s = monitor_mod._history_sample(parsed)
        assert s["gpu_util"] is None and s["gpu_mem_pct"] is None and s["gpu_temp"] is None
        assert s["mem_pct"] == 10  # 系统内存照记

    def test_history_sample_missing_keys(self):
        s = monitor_mod._history_sample({})
        assert all(s[k] is None for k in ("gpu_util", "gpu_mem_pct", "gpu_temp", "mem_pct", "load1"))
        s2 = monitor_mod._history_sample(None)
        assert s2["gpu_util"] is None

    def test_downsample_passthrough_and_buckets(self):
        pts = [{"t": i, "gpu_util": float(i)} for i in range(100)]
        assert monitor_mod._downsample(pts, 240) == pts  # 不超限原样返回
        small = monitor_mod._downsample(pts, 10)
        assert len(small) == 10
        assert [p["t"] for p in small] == sorted(p["t"] for p in small)  # 时间升序
        assert small[0]["gpu_util"] == pytest.approx(4.5)  # 第一桶 0..9 的均值

    def test_downsample_none_values_skipped(self):
        pts = [{"t": i, "gpu_util": None if i % 2 else float(i)} for i in range(100)]
        out = monitor_mod._downsample(pts, 10)
        assert len(out) == 10
        assert all(isinstance(p["gpu_util"], float) for p in out)

    def test_record_history_ring_and_isolation(self, monkeypatch):
        monkeypatch.setattr(monitor_mod, "HISTORY_MINUTES", 0)  # maxlen 退化到 2
        monitor_mod.history.clear()
        try:
            gpu = {"name": "GPU", "util": 50, "temp": 60, "mem_used": "1GB", "mem_total": "2GB"}
            monitor_mod._record_history({"spark": {"gpu": gpu, "mem": {"percent": 10}, "load": [1]}})
            monitor_mod._record_history({"spark": {"gpu": {"name": "GPU", "util": 60}, "mem": {}, "load": []}})
            monitor_mod._record_history({"spark": {"gpu": {"name": "GPU", "util": 70}, "mem": {}, "load": []}})
            monitor_mod._record_history({"amd395": {"gpu": {"name": "N/A"}, "mem": {"percent": 20}, "load": []}})
            spark_buf = monitor_mod.history["spark"]
            assert spark_buf.maxlen == 2
            assert [s["gpu_util"] for s in spark_buf] == [60, 70]  # 环形淘汰最早的
            assert monitor_mod.history["amd395"][0]["gpu_util"] is None  # 无卡主机
            assert monitor_mod.history["amd395"][0]["mem_pct"] == 20
        finally:
            monitor_mod.history.clear()

    def test_history_endpoint_shape(self):
        monitor_mod.history.clear()
        try:
            gpu = {"name": "GPU", "util": 50, "temp": 60,
                   "mem_used": "60000MiB", "mem_total": "120000MiB"}
            monitor_mod._record_history({"spark": {"gpu": gpu, "mem": {"percent": 50}, "load": [1.0]}})
            h = _mk_monitor_handler("/api/history")
            h.do_GET()
            payload = h.captured["json"][0]
            assert payload["interval"] == monitor_mod.COLLECT_INTERVAL
            assert payload["minutes"] == monitor_mod.HISTORY_MINUTES
            assert "spark" in payload["hosts"]
            pts = payload["hosts"]["spark"]["points"]
            assert len(pts) == 1
            assert pts[0]["gpu_util"] == 50
            assert pts[0]["gpu_mem_pct"] == 50.0
            assert "name" in payload["hosts"]["spark"]
        finally:
            monitor_mod.history.clear()



# ============ 模型用量统计（复刻自 OpenRouter/new-api 类网关分析） ============
import json as _json  # noqa: E402


class TestAggregateUsage:
    """LiteLLM 用量聚合：两种端点形状 / 防御性解析 / 没开库时降级"""

    def test_spend_logs_shape(self):
        sections = {
            "SPEND": _json.dumps([
                {"model": "default", "spend": "0.0012", "total_tokens": 1500},
                {"model": "default", "spend": "0.0008", "total_tokens": 900},
                {"model": "qwen-pro", "spend": "0.002", "total_tokens": 3000},
            ])
        }
        r = monitor_mod._aggregate_usage(sections)
        assert r["enabled"] is True
        assert r["total"]["requests"] == 3
        assert r["total"]["tokens"] == 5400
        assert r["total"]["spend"] == pytest.approx(0.004, abs=1e-6)
        assert r["models"][0]["model"] == "default"  # 2 次排前
        assert r["models"][0]["requests"] == 2
        assert r["models"][1]["model"] == "qwen-pro"

    def test_activity_shape(self):
        sections = {
            "ACTIVITY": _json.dumps({"models": [
                {"model": "default", "n_requests": "120", "total_tokens": "500000", "spend": "0.52"},
                {"model": "dsv4", "n_requests": "45", "total_tokens": "180000", "spend": "0.10"},
            ]})
        }
        r = monitor_mod._aggregate_usage(sections)
        assert r["total"]["requests"] == 165
        assert r["total"]["tokens"] == 680000
        assert r["total"]["spend"] == pytest.approx(0.62)
        assert [m["model"] for m in r["models"]] == ["default", "dsv4"]

    def test_both_sources_merged(self):
        sections = {
            "SPEND": _json.dumps([{"model": "a", "spend": 1, "total_tokens": 10}]),
            "ACTIVITY": _json.dumps({"logs": [{"model": "a", "n_requests": 5, "total_tokens": 100, "spend": 2}]}),
        }
        r = monitor_mod._aggregate_usage(sections)
        assert r["total"]["requests"] == 6
        assert r["total"]["tokens"] == 110
        assert r["total"]["spend"] == 3.0

    def test_missing_fields_default(self):
        sections = {
            "SPEND": _json.dumps([{"model": "a"}, {"spend": "x", "total_tokens": None}, {"model": 123}]),
        }
        r = monitor_mod._aggregate_usage(sections)
        assert r["total"]["requests"] == 3
        assert r["total"]["spend"] == 0.0
        names = {m["model"] for m in r["models"]}
        assert "unknown" in names  # 模型名缺失不丢数据，归入 unknown

    def test_empty_and_bad_json_degrade(self):
        assert monitor_mod._aggregate_usage({})["enabled"] is False
        assert monitor_mod._aggregate_usage({"SPEND": _json.dumps({"detail": "error"})})["enabled"] is False
        assert monitor_mod._aggregate_usage({"ACTIVITY": "not json at all"})["enabled"] is False
        assert monitor_mod._aggregate_usage({"SPEND": "[]"})["enabled"] is False

    def test_usage_endpoint_wiring(self):
        with monitor_mod.usage_lock:
            monitor_mod.usage_state.clear()
            monitor_mod.usage_state.update({
                "enabled": True,
                "total": {"requests": 2, "tokens": 100, "spend": 0.1},
                "models": [{"model": "default", "requests": 2, "tokens": 100, "spend": 0.1}],
                "last_update": 123.0,
            })
        try:
            h = _mk_monitor_handler("/api/usage")
            h.do_GET()
            payload = h.captured["json"][0]
            assert payload["enabled"] is True
            assert payload["total"]["requests"] == 2
            assert payload["models"][0]["model"] == "default"
        finally:
            with monitor_mod.usage_lock:
                monitor_mod.usage_state.clear()
                monitor_mod.usage_state.update({
                    "enabled": False,
                    "total": {"requests": 0, "tokens": 0, "spend": 0.0},
                    "models": [],
                    "last_update": 0,
                })

    def test_sync_config_track_usage_flag(self, monkeypatch):
        """SPARK_LITELLM_TRACK_USAGE=1 时写出的配置带 sqlite 用量库；默认不带"""
        written = []

        def fake_ssh_exec(cmd, timeout=10):
            written.append(cmd)
            return ""  # existing 不含当前端口 → 触发写入

        monkeypatch.setattr(monitor_mod, "ssh_exec", fake_ssh_exec)
        monkeypatch.setattr(monitor_mod, "_restart_litellm_process", lambda: None)
        models = [{
            "id": "q",
            "active_backend": "vllm",
            "backends": {"vllm": {"port": 8001}},
            "model_path": "/models/qwen",
        }]

        monkeypatch.setenv("SPARK_LITELLM_TRACK_USAGE", "1")
        monitor_mod.sync_litellm_config("q", models)
        writes = [c for c in written if "printf" in c and "litellm_config.yaml" in c]
        assert writes, "应触发配置写入"
        assert "database_url" in writes[0] and "sqlite" in writes[0]

        written.clear()
        monkeypatch.delenv("SPARK_LITELLM_TRACK_USAGE")
        monitor_mod.sync_litellm_config("q", models)
        writes = [c for c in written if "printf" in c and "litellm_config.yaml" in c]
        assert writes, "端口不一致应再次写入"
        assert "database_url" not in writes[0]


class TestClassifySshError:
    """SSH 异常文本分类：供面板展示中文提示，不改变任何连接行为"""

    @pytest.mark.parametrize("msg,kind", [
        ("Error reading SSH protocol banner", "banner_missing"),
        ("Connection closed by remote host", "banner_missing"),
        ("No existing session", "banner_missing"),
        ("Connection timed out during banner exchange", "banner_missing"),
        ("Authentication failed.", "auth_failed"),
        ("Permission denied (publickey).", "auth_failed"),
        ("Bad authentication type", "auth_failed"),
        ("[Errno 61] Connection refused", "refused"),
        ("timed out", "timeout"),
        ("TimeoutError: timed out", "timeout"),
        ("getaddrinfo failed", "network"),
        ("No route to host", "network"),
        ("Network is unreachable", "network"),
        ("something totally unexpected", "unknown"),
    ])
    def test_classify(self, msg, kind):
        assert ssh_utils.classify_ssh_error(msg) == kind

    @pytest.mark.parametrize("msg", ["", None])
    def test_classify_empty(self, msg):
        assert ssh_utils.classify_ssh_error(msg) == "unknown"

    def test_hints_cover_all_kinds(self):
        # 每个分类键都必须有中文提示，面板才能直接展示
        assert ssh_utils.classify_ssh_error("x") in ssh_utils.SSH_ERROR_HINTS
        for key in ("banner_missing", "auth_failed", "timeout",
                    "refused", "network", "unknown"):
            assert key in ssh_utils.SSH_ERROR_HINTS
            assert ssh_utils.SSH_ERROR_HINTS[key]


class TestFailureCooldown:
    """熔断冷却：连续失败每满阈值翻倍，封顶 SSH_CIRCUIT_COOLDOWN_MAX"""

    @pytest.mark.parametrize("failures,expected", [
        (0, 60), (5, 60), (9, 60),
        (10, 60), (20, 120), (30, 240), (40, 480),
        (50, 960), (60, 1800), (200, 1800),
    ])
    def test_cooldown_curve(self, failures, expected):
        assert ssh_utils.failure_cooldown(failures) == expected

    def test_cooldown_monotonic_and_capped(self):
        prev = 0
        for failures in range(0, 400, 5):
            cur = ssh_utils.failure_cooldown(failures)
            assert cur >= prev
            assert cur <= ssh_utils.SSH_CIRCUIT_COOLDOWN_MAX
            prev = cur
