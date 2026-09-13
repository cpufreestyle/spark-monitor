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
