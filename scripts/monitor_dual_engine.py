#!/usr/bin/env python3
"""
实时监控 vLLM 和 SGLang 状态
显示: 在线状态、延迟、GPU 使用率、请求数
"""

import requests
import time
import sys
from datetime import datetime

VLLM_URL = "http://73.237.141.115:4000"
SGLANG_URL = "http://73.237.141.115:4001"

def check_health(url):
    """检查引擎健康状态"""
    try:
        start = time.time()
        resp = requests.get(f"{url}/v1/models", timeout=5)
        latency = (time.time() - start) * 1000  # ms
        
        if resp.status_code == 200:
            models = resp.json().get("data", [])
            model_names = [m.get("id", "unknown") for m in models]
            return True, latency, model_names
        return False, None, None
    except:
        return False, None, None

def get_gpu_stats(server):
    """尝试获取 GPU 统计（需要服务器权限）"""
    # 这里可以通过 SSH 执行 nvidia-smi
    # 暂时返回占位符
    return {
        "gpu_util": "N/A",
        "memory_used": "N/A",
        "memory_total": "N/A"
    }

def format_uptime(seconds):
    """格式化运行时间"""
    if not seconds:
        return "N/A"
    
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    
    if hours > 0:
        return f"{hours}h {minutes}m"
    elif minutes > 0:
        return f"{minutes}m {secs}s"
    else:
        return f"{secs}s"

def monitor(interval=5):
    """主监控循环"""
    print("="*80)
    print("  vLLM + SGLang 双引擎监控")
    print("  按 Ctrl+C 退出")
    print("="*80)
    print()
    
    start_time = time.time()
    iteration = 0
    
    while True:
        iteration += 1
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        # 清空屏幕（可选）
        # os.system('clear' if os.name == 'posix' else 'cls')
        
        print(f"\033[H\033[J", end="")  # 清屏（ANSI）
        print("="*80)
        print(f"  vLLM + SGLang 双引擎监控")
        print(f"  时间: {current_time}  |  运行: {format_uptime(time.time() - start_time)}  |  刷新: {interval}s")
        print("="*80)
        print()
        
        # ============ vLLM 状态 ============
        print("┌─────────────────────────────────────────────────────────────────────────────┐")
        print("│  vLLM (端口 4000)                                                        │")
        print("├─────────────────────────────────────────────────────────────────────────────┤")
        
        vllm_online, vllm_latency, vllm_models = check_health(VLLM_URL)
        
        if vllm_online:
            print(f"│  ✅ 状态: 在线{' ' * 60}│")
            print(f"│  延迟: {vllm_latency:.1f} ms{' ' * 57}│")
            print(f"│  模型: {', '.join(vllm_models) if vllm_models else 'N/A'}{' ' * (70 - len(', '.join(vllm_models) if vllm_models else 'N/A'))}│")
        else:
            print("│  ❌ 状态: 离线                                                              │")
            print("│  请运行: ssh root@73.237.141.115 'bash ~/start_vllm.sh'                    │")
        
        print("└─────────────────────────────────────────────────────────────────────────────┘")
        print()
        
        # ============ SGLang 状态 ============
        print("┌─────────────────────────────────────────────────────────────────────────────┐")
        print("│  SGLang (端口 4001)                                                      │")
        print("├─────────────────────────────────────────────────────────────────────────────┤")
        
        sglang_online, sglang_latency, sglang_models = check_health(SGLANG_URL)
        
        if sglang_online:
            print(f"│  ✅ 状态: 在线{' ' * 60}│")
            print(f"│  延迟: {sglang_latency:.1f} ms{' ' * 57}│")
            print(f"│  模型: {', '.join(sglang_models) if sglang_models else 'N/A'}{' ' * (70 - len(', '.join(sglang_models) if sglang_models else 'N/A'))}│")
        else:
            print("│  ❌ 状态: 离线                                                              │")
            print("│  请运行: ssh root@73.237.141.115 'bash ~/start_sglang.sh'                  │")
        
        print("└─────────────────────────────────────────────────────────────────────────────┘")
        print()
        
        # ============ 性能对比 ============
        if vllm_online and sglang_online:
            print("┌─────────────────────────────────────────────────────────────────────────────┐")
            print("│  性能对比 (延迟)                                                          │")
            print("├─────────────────────────────────────────────────────────────────────────────┤")
            
            if vllm_latency and sglang_latency:
                faster = "vLLM" if vllm_latency < sglang_latency else "SGLang"
                print(f"│  更快的引擎: {faster}{' ' * (66 - len(faster))}│")
                print(f"│  延迟差: {abs(vllm_latency - sglang_latency):.1f} ms{' ' * 54}│")
            
            print("└─────────────────────────────────────────────────────────────────────────────┘")
            print()
        
        # ============ 推荐 ============
        print("┌─────────────────────────────────────────────────────────────────────────────┐")
        print("│  推荐操作                                                                │")
        print("├─────────────────────────────────────────────────────────────────────────────┤")
        
        if not vllm_online and not sglang_online:
            print("│  ❌ 两个引擎都离线，请检查服务器                                        │")
            print("│     ssh root@73.237.141.115 'bash ~/start_vllm.sh'                    │")
        elif not vllm_online:
            print("│  ⚠️  vLLM 离线，建议切换到 SGLang                                      │")
            print("│     python3 ~/.qclaw/workspace/scripts/setup_ccswitch_dual_engine.py sglang │")
        elif not sglang_online:
            print("│  ⚠️  SGLang 离线，建议切换到 vLLM                                      │")
            print("│     python3 ~/.qclaw/workspace/scripts/setup_ccswitch_dual_engine.py vllm   │")
        else:
            print("│  ✅ 两个引擎都在线，可以随时切换                                        │")
            print("│     切换命令: bash ~/.qclaw/workspace/scripts/switch_codex_engine.sh    │")
        
        print("└─────────────────────────────────────────────────────────────────────────────┘")
        print()
        
        print(f"刷新次数: {iteration}  |  下次刷新: {interval}秒后  |  Ctrl+C 退出")
        print("="*80)
        
        # 等待
        try:
            time.sleep(interval)
        except KeyboardInterrupt:
            print("\n\n监控已停止")
            break

def main():
    import argparse
    parser = argparse.ArgumentParser(description="监控 vLLM 和 SGLang 状态")
    parser.add_argument("--interval", type=int, default=5, help="刷新间隔（秒），默认 5")
    args = parser.parse_args()
    
    try:
        monitor(args.interval)
    except KeyboardInterrupt:
        print("\n\n监控已停止")
        sys.exit(0)

if __name__ == "__main__":
    main()
