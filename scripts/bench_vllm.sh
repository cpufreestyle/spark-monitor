#!/bin/bash
# bench_vllm.sh — 测本机 vLLM 实例的生成速度
# 用法: bash bench_vllm.sh [端口] [生成token数] [重复次数]
set -u

PORT="${1:-8014}"
NTOK="${2:-128}"
REPEAT="${3:-3}"
URL="http://127.0.0.1:${PORT}/v1/completions"

echo "=== vLLM 速度测试 (端口 $PORT, $NTOK tokens × $REPEAT 次) ==="

# 取模型名
MODEL=$(curl -s --max-time 10 "http://127.0.0.1:${PORT}/v1/models" | python3 -c "
import sys, json
try:
    d = json.load(sys.stdin)
    print(d['data'][0]['id'])
except Exception:
    print('')
" 2>/dev/null)
[ -z "$MODEL" ] && { echo "无法获取模型名"; exit 1; }
echo "模型: $MODEL"

python3 - "$URL" "$MODEL" "$NTOK" "$REPEAT" <<'PY'
import json, sys, time, urllib.request

url, model, ntok, repeat = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
body = json.dumps({
    "model": model,
    "prompt": "Explain how GPU memory works in one paragraph:",
    "max_tokens": ntok,
    "temperature": 0,
}).encode()

times, toks = [], []
for i in range(repeat):
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.load(r)
    dt = time.time() - t0
    n = (d.get("usage") or {}).get("completion_tokens", 0)
    times.append(dt)
    toks.append(n)
    print(f"  #{i+1}: {dt:.2f}s / {n} tok = {n/dt:.1f} tok/s")

best = max(t / n for t, n in zip(times, toks)) if all(toks) else 0
avg = sum(t / n for t, n in zip(times, toks)) / len(times) if all(toks) else 0
print(f"  平均: {1/avg:.1f} tok/s | 最好: {1/best:.1f} tok/s")

# 长提示的预填充速度
long_prompt = "The quick brown fox jumps over the lazy dog. " * 200
body2 = json.dumps({"model": model, "prompt": long_prompt, "max_tokens": 8,
                    "temperature": 0}).encode()
req2 = urllib.request.Request(url, data=body2, headers={"Content-Type": "application/json"})
t0 = time.time()
with urllib.request.urlopen(req2, timeout=300) as r:
    d2 = json.load(r2)
dt2 = time.time() - t0
pn = (d2.get("usage") or {}).get("prompt_tokens", 0)
print(f"  预填充: {pn} tok / {dt2:.2f}s = {pn/dt2:.0f} tok/s")
PY
