#!/usr/bin/env python3
"""
对比测试 vLLM 和 SGLang 性能
"""
import os
import requests
import time
import json
import sys
from urllib.parse import urlparse


def _env_url(name: str) -> str:
    """从环境变量读取引擎地址并校验（仅允许 http/https，防 SSRF）"""
    base = os.environ.get(name, "").strip()
    if not base:
        print(f"❌ 未配置 {name}（例如 http://<server>:<port>）", flush=True)
        sys.exit(1)
    parsed = urlparse(base if "//" in base else f"http://{base}")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        print(f"❌ {name} 格式非法: {base}", flush=True)
        sys.exit(1)
    return f"{parsed.scheme}://{parsed.netloc}/v1/chat/completions"


VLLM_URL = _env_url("BENCH_VLLM_BASE")
SGLANG_URL = _env_url("BENCH_SGLANG_BASE")

LONG_PROMPT = "You are a helpful assistant. " * 300  # ~3K tokens

def test_engine(name, url, use_cache=False):
    """测试单个引擎"""
    print(f"\n{'='*60}")
    print(f"测试引擎: {name}")
    print(f"{'='*60}")
    
    headers = {"Content-Type": "application/json"}
    
    # 测试 1: 短提示词
    print("\n[测试 1] 短提示词 (~50 tokens)...")
    payload_short = {
        "model": "Qwen3.6-27B",
        "messages": [{"role": "user", "content": "Hi, respond in 10 words"}],
        "max_tokens": 20,
        "temperature": 0.7
    }
    
    start = time.time()
    try:
        resp = requests.post(url, headers=headers, json=payload_short, timeout=30)
        elapsed = time.time() - start
        result = resp.json()
        usage = result.get("usage", {})
        print(f"  ✅ 时间: {elapsed:.2f}s")
        print(f"  Tokens: {usage.get('total_tokens', 'N/A')}")
        print(f"  响应: {result.get('choices', [{}])[0].get('message', {}).get('content', '')[:50]}...")
    except Exception as e:
        print(f"  ❌ 错误: {e}")
        return None
    
    # 测试 2: 长提示词（首次，冷启动）
    print("\n[测试 2] 长提示词 (冷启动)...")
    payload_long = {
        "model": "Qwen3.6-27B",
        "messages": [
            {"role": "system", "content": LONG_PROMPT},
            {"role": "user", "content": "Summarize the system prompt in 1 sentence"}
        ],
        "max_tokens": 50,
        "temperature": 0.7
    }
    
    start = time.time()
    try:
        resp = requests.post(url, headers=headers, json=payload_long, timeout=60)
        elapsed_cold = time.time() - start
        result = resp.json()
        usage = result.get("usage", {})
        print(f"  ✅ 时间: {elapsed_cold:.2f}s")
        print(f"  Prompt tokens: {usage.get('prompt_tokens', 'N/A')}")
    except Exception as e:
        print(f"  ❌ 错误: {e}")
        elapsed_cold = None
    
    # 测试 3: 长提示词（热启动，应该使用缓存）
    if use_cache and elapsed_cold:
        print("\n[测试 3] 长提示词 (热启动，期望缓存加速)...")
        start = time.time()
        try:
            resp = requests.post(url, headers=headers, json=payload_long, timeout=60)
            elapsed_warm = time.time() - start
            result = resp.json()
            usage = result.get("usage", {})
            print(f"  ✅ 时间: {elapsed_warm:.2f}s")
            print(f"  Prompt tokens: {usage.get('prompt_tokens', 'N/A')}")
            
            if elapsed_warm and elapsed_cold:
                speedup = elapsed_cold / elapsed_warm
                print(f"\n  加速比: {speedup:.1f}x")
                if speedup > 2:
                    print("  ✅ 缓存生效！")
                else:
                    print("  ⚠️  缓存可能未生效")
        except Exception as e:
            print(f"  ❌ 错误: {e}")
    
    return {"short": elapsed, "cold": elapsed_cold, "warm": elapsed_warm if use_cache else None}

def main():
    print("="*60)
    print("  vLLM vs SGLang 性能对比")
    print("="*60)
    print("\n按 Ctrl+C 取消\n")
    
    # 测试 vLLM
    print("\n🔍 检查 vLLM (端口 4000)...")
    try:
        r = requests.get(VLLM_URL.replace("/chat/completions", "/models"), timeout=5)
        print("✅ vLLM 在线")
        vllm_results = test_engine("vLLM", VLLM_URL, use_cache=True)
    except:
        print("❌ vLLM 离线，请先启动: bash ~/start_vllm_with_cache.sh")
        vllm_results = None
    
    # 测试 SGLang
    print("\n🔍 检查 SGLang (端口 4001)...")
    try:
        r = requests.get(SGLANG_URL.replace("/chat/completions", "/models"), timeout=5)
        print("✅ SGLang 在线")
        sglang_results = test_engine("SGLang", SGLANG_URL, use_cache=True)
    except:
        print("❌ SGLang 离线，请先启动: bash ~/start_sglang.sh")
        sglang_results = None
    
    # 对比结果
    print("\n" + "="*60)
    print("  对比结果")
    print("="*60)
    
    if vllm_results and sglang_results:
        print("\n短提示词延迟:")
        print(f"  vLLM:   {vllm_results['short']:.2f}s")
        print(f"  SGLang: {sglang_results['short']:.2f}s")
        
        if vllm_results['cold'] and sglang_results['cold']:
            print("\n长提示词 (冷启动):")
            print(f"  vLLM:   {vllm_results['cold']:.2f}s")
            print(f"  SGLang: {sglang_results['cold']:.2f}s")
        
        if vllm_results['warm'] and sglang_results['warm']:
            print("\n长提示词 (热启动，缓存):")
            print(f"  vLLM:   {vllm_results['warm']:.2f}s")
            print(f"  SGLang: {sglang_results['warm']:.2f}s")
            
            print("\n🏆 缓存加速比:")
            vllm_speedup = vllm_results['cold'] / vllm_results['warm']
            sglang_speedup = sglang_results['cold'] / sglang_results['warm']
            print(f"  vLLM:   {vllm_speedup:.1f}x")
            print(f"  SGLang: {sglang_speedup:.1f}x")
            
            if sglang_speedup > vllm_speedup:
                print("\n✅ SGLang 缓存性能更好！")
            else:
                print("\n✅ vLLM 缓存性能更好！")
    
    print("\n" + "="*60)
    print("  建议")
    print("="*60)
    print("\n- 高并发场景: 使用 vLLM")
    print("- 长提示词 + 多轮对话: 使用 SGLang")
    print("- 切换命令: bash switch_codex_engine.sh")
    print("")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n❌ 测试被用户取消")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ 错误: {e}")
        sys.exit(1)
