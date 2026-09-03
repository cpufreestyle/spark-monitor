#!/usr/bin/env python3
"""
CC Switch 插件 - 引擎切换
在 CC Switch 数据库中添加两个 provider，一键切换
"""

import sqlite3
import os
import json
from pathlib import Path

CC_SWITCH_DB = Path.home() / ".cc-switch" / "cc-switch.db"
CODEX_CONFIG = Path.home() / ".codex" / "config.toml"

def check_dependencies():
    """检查依赖"""
    print("="*60)
    print("  检查依赖")
    print("="*60)
    
    # 检查 CC Switch
    if not CC_SWITCH_DB.exists():
        print(f"❌ CC Switch 数据库未找到: {CC_SWITCH_DB}")
        print("请先安装 CC Switch")
        return False
    
    print(f"✅ CC Switch 数据库: {CC_SWITCH_DB}")
    
    # 检查 Codex 配置
    if not CODEX_CONFIG.exists():
        print(f"❌ Codex 配置未找到: {CODEX_CONFIG}")
        return False
    
    print(f"✅ Codex 配置: {CODEX_CONFIG}")
    return True

def create_cc_switch_providers():
    """在 CC Switch 中创建两个 provider"""
    print("\n" + "="*60)
    print("  创建 CC Switch Providers")
    print("="*60)
    
    conn = sqlite3.connect(CC_SWITCH_DB)
    cursor = conn.cursor()
    
    # 检查表结构
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = [row[0] for row in cursor.fetchall()]
    print(f"数据库表: {tables}")
    
    if 'providers' not in tables:
        print("❌ 未找到 providers 表")
        conn.close()
        return False
    
    # 检查是否已有这两个 provider
    cursor.execute("SELECT id, name FROM providers WHERE name LIKE '%vLLM%' OR name LIKE '%SGLang%'")
    existing = cursor.fetchall()
    
    if existing:
        print(f"⚠️  已存在的 provider: {existing}")
        response = input("是否覆盖? (y/n): ")
        if response.lower() != 'y':
            print("取消操作")
            conn.close()
            return False
        
        # 删除旧的
        cursor.execute("DELETE FROM providers WHERE name LIKE '%vLLM%' OR name LIKE '%SGLang%'")
        print("✅ 已删除旧的 provider")
    
    # vLLM provider 配置
    vllm_config = {
        "auth": {
            "OPENAI_API_KEY": "test"
        },
        "config": """model_provider = "custom"
model = "Qwen3.6-27B"
model_reasoning_effort = "high"
disable_response_storage = true
model_catalog_json = "cc-switch-model-catalog.json"

[model_providers]
[model_providers.custom]
name = "vllm"
base_url = "http://73.237.141.115:4000/v1"
wire_api = "responses"
requires_openai_auth = true

[projects]
[projects."/Users/a1-6"]
trust_level = "trusted"

[features]
js_repl = false
"""
    }
    
    # SGLang provider 配置
    sglang_config = {
        "auth": {
            "OPENAI_API_KEY": "test"
        },
        "config": """model_provider = "custom"
model = "Qwen3.6-27B"
model_reasoning_effort = "high"
disable_response_storage = true
model_catalog_json = "cc-switch-model-catalog.json"

[model_providers]
[model_providers.custom]
name = "sglang"
base_url = "http://73.237.141.115:4001/v1"
wire_api = "responses"
requires_openai_auth = true

[projects]
[projects."/Users/a1-6"]
trust_level = "trusted"

[features]
js_repl = false
"""
    }
    
    # 插入 vLLM provider
    cursor.execute("""
        INSERT INTO providers (id, name, app_type, is_current, settings_config)
        VALUES (?, ?, ?, ?, ?)
    """, (
        "vllm-local",
        "vLLM (Local)",
        "codex",
        0,
        json.dumps(vllm_config)
    ))
    print("✅ 已创建 vLLM provider")
    
    # 插入 SGLang provider
    cursor.execute("""
        INSERT INTO providers (id, name, app_type, is_current, settings_config)
        VALUES (?, ?, ?, ?, ?)
    """, (
        "sglang-local",
        "SGLang (Local)",
        "codex",
        0,
        json.dumps(sglang_config)
    ))
    print("✅ 已创建 SGLang provider")
    
    conn.commit()
    conn.close()
    
    print("\n" + "="*60)
    print("  完成!")
    print("="*60)
    print("\n现在可以在 CC Switch 中切换引擎:")
    print("  1. 打开 CC Switch")
    print("  2. 选择 'vLLM (Local)' 或 'SGLang (Local)'")
    print("  3. 点击 '设为当前'")
    print("")
    print("或者运行: python3 switch_engine_ccswitch.py vllm")
    print("          python3 switch_engine_ccswitch.py sglang")
    
    return True

def switch_provider(engine):
    """切换当前 provider"""
    # 引擎白名单校验，防止任意值拼入 provider id / SQL 参数
    if engine not in ("vllm", "sglang"):
        print(f"❌ 不支持的引擎: {engine}（仅允许 vllm / sglang）")
        return False
    print(f"\n切换到: {engine}")
    
    provider_id = f"{engine}-local"
    
    conn = sqlite3.connect(CC_SWITCH_DB)
    cursor = conn.cursor()
    
    # 检查 provider 是否存在
    cursor.execute("SELECT id, name FROM providers WHERE id = ?", (provider_id,))
    result = cursor.fetchone()
    
    if not result:
        print(f"❌ Provider 未找到: {provider_id}")
        print("请先运行: python3 setup_ccswitch_dual_engine.py")
        conn.close()
        return False
    
    print(f"✅ 找到 provider: {result[1]}")
    
    # 重置所有 provider 的 is_current
    cursor.execute("UPDATE providers SET is_current = 0 WHERE app_type = 'codex'")
    
    # 设置当前 provider
    cursor.execute("UPDATE providers SET is_current = 1 WHERE id = ?", (provider_id,))
    
    conn.commit()
    conn.close()
    
    print(f"✅ 已切换到 {engine.upper()}")
    print("\n请重启 Codex App 以应用配置")
    
    return True

def main():
    if not check_dependencies():
        return
    
    import sys
    if len(sys.argv) > 1:
        # 命令行模式: python3 script.py vllm|sglang
        engine = sys.argv[1].lower()
        if engine in ['vllm', 'sglang']:
            switch_provider(engine)
        else:
            print("用法: python3 script.py [vllm|sglang]")
    else:
        # 交互模式
        create_cc_switch_providers()

if __name__ == "__main__":
    main()
