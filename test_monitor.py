"""
monitor.py 核心路径最小验证覆盖
覆盖：_parse_sections, _to_num, parse_raw, check_model_alert, check_memory_protection, generate_model_config
"""
import json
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

        def fake_ssh_exec(cmd, **kw):
            stopped_cmds.append(cmd)
            return ""

        monkeypatch.setattr("monitor.ssh_exec", fake_ssh_exec)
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
