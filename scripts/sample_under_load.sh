#!/bin/bash
# sample_under_load.sh — 在 llama-server 持续生成时高频采样 GPU 状态
# 用法: bash sample_under_load.sh [端口] [生成token数]
set -u

PORT="${1:-8014}"
NPREDICT="${2:-800}"
TMP=/tmp/load_sample.csv

echo "=== 负载采样（端口 ${PORT}，生成 ${NPREDICT} token）==="

# 后台发起长生成
curl -s --max-time 300 "http://127.0.0.1:${PORT}/completion" \
  -H 'Content-Type: application/json' \
  -d "{\"prompt\":\"Write a long technical essay about GPU architecture:\",\"n_predict\":${NPREDICT},\"temperature\":0}" \
  -o /tmp/load_gen.json &
GEN_PID=$!

sleep 2  # 等生成进入稳定阶段

: > "$TMP"
for _ in $(seq 1 24); do
  nvidia-smi --query-gpu=clocks.sm,power.draw,temperature.gpu,utilization.gpu,clocks_throttle_reasons.active \
    --format=csv,noheader >> "$TMP"
  sleep 0.5
done

wait "$GEN_PID" 2>/dev/null

echo "--- 采样结果（SM MHz | 功耗 W | 温度 | 利用率 % | 限频位）"
cat "$TMP"

echo
echo "--- 统计"
python3 - "$TMP" <<'PY'
import sys
rows = []
for line in open(sys.argv[1]):
    p = [x.strip() for x in line.split(',')]
    if len(p) >= 5:
        try:
            rows.append((float(p[0]), float(p[1].replace('W', '')),
                         float(p[2]), float(p[3].replace('%', '')), p[4]))
        except ValueError:
            pass
if not rows:
    print('无有效采样')
    raise SystemExit
clk = [r[0] for r in rows]
pw = [r[1] for r in rows]
ut = [r[4] for r in rows]
print(f'  SM 频率: 最低 {min(clk):.0f} / 平均 {sum(clk)/len(clk):.0f} / 最高 {max(clk):.0f} MHz')
print(f'  功耗:    最低 {min(pw):.1f} / 平均 {sum(pw)/len(pw):.1f} / 最高 {max(pw):.1f} W')
print(f'  限频位:  {sorted(set(ut))}')
PY

echo
echo "--- 生成耗时（来自 llama.cpp timings）"
python3 -c "
import json
try:
    d = json.load(open('/tmp/load_gen.json'))
    t = d.get('timings') or {}
    print('  生成 %.1f tok/s | 提示 %.0f tok/s | %d token' % (
        t.get('predicted_per_second', 0), t.get('prompt_per_second', 0), t.get('predicted_n', 0)))
except Exception as e:
    print('  读取失败:', e)
"
