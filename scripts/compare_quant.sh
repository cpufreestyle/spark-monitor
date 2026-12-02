#!/bin/bash
# compare_quant.sh — Q8_K_XL vs Q4_K_XL 任务级质量对比（在 DGX 上串行运行）
# 依赖: tmux、curl、python3；llama_bench_serve.sh 的 E/F 配置
# 用法: bash compare_quant.sh
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
SERVE="$HERE/llama_bench_serve.sh"
PORT=8015
TMUX=llamabench
LOG=/tmp/llamabench.log
OUT=/home/Developer/spark/train
MODEL_NAME=gguf

QUESTIONS=(
  "GPU 利用率 100% 且温度 80 度，第一步排查什么？给出具体命令"
  "SSH 日志大量 root 爆破失败，3 条加固措施"
  "磁盘 95%，一条命令找出最大文件"
  "容器反复 OOMKilled，如何定位内存上限配置？"
  "vLLM 服务 503，但进程还在，最可能的原因和排查顺序？"
  "如何在不重启服务的前提下查看 Python 进程当前内存占用？"
  "tmux 会话断开后进程还在吗？如何正确后台化长任务？"
  "Prometheus 抓取目标 down，如何快速判断是Exporter挂了还是网络问题？"
  "如何限制某个容器最多用 16G 内存？docker 命令写出来"
  "内核日志里出现 GPU Xid 错误，代表什么？如何进一步定位？"
)

SYSTEM="你是运维助手。回答要点式，尽量给出可执行的命令。"

wait_ready() {
  local i
  for i in $(seq 1 90); do
    [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:${PORT}/health")" = "200" ] && return 0
    sleep 3
  done
  return 1
}

run_tag() {
  local tag="$1" cfg="$2"
  echo "=== [$tag] 启动 llama-server (配置 $cfg) ==="
  tmux kill-session -t "$TMUX" 2>/dev/null
  sleep 2
  tmux new-session -d -s "$TMUX" "$SERVE" "$cfg"
  if ! wait_ready; then
    echo "  ❌ 启动失败:"; grep -iE 'error|failed|out of memory' "$LOG" 2>/dev/null | tail -3 | cut -c1-140
    return 1
  fi
  echo "  ✅ 就绪"
  local f="$OUT/quant_cmp_${tag}.jsonl"
  : > "$f"
  local i q payload escaped resp tok sec
  for i in 1 2 3 4 5 6 7 8 9 10; do
    q="${QUESTIONS[$((i-1))]}"
    # payload 生成：python3 -c 一行式（嵌套 heredoc 在 tmux/bash -c 下会静默失败返回空）
    payload=$(SYSTEM="$SYSTEM" q="$q" MODEL="$MODEL_NAME" python3 -c 'import json, os; print(json.dumps({"model": os.environ["MODEL"], "messages": [{"role": "system", "content": os.environ["SYSTEM"]}, {"role": "user", "content": os.environ["q"]}], "max_tokens": 700, "temperature": 0.2}))')
    printf '%s' "$payload" > /tmp/quant_payload.json
    local t0=$(date +%s)
    resp=$(curl -s -m 200 "http://127.0.0.1:${PORT}/v1/chat/completions" \
      -H 'Content-Type: application/json' -d @/tmp/quant_payload.json)
    sec=$(( $(date +%s) - t0 ))
    printf '%s' "$resp" > /tmp/quant_resp.json
    SYSTEM="$tag" Q="$q" SEC="$sec" python3 -c 'import json, os
try:
    d = json.load(open("/tmp/quant_resp.json"))
    m = d["choices"][0]["message"]
    # 思考链占 token 时 content 可能为空——取 content 或 reasoning 兜底
    text = (m.get("content") or m.get("reasoning_content") or "").strip()
    rec = {"tag": os.environ["SYSTEM"], "q": os.environ["Q"],
           "answer": text,
           "tokens": d["usage"]["completion_tokens"],
           "sec": int(os.environ["SEC"]), "ok": bool(text)}
except Exception as e:
    rec = {"tag": os.environ["SYSTEM"], "q": os.environ["Q"],
           "answer": f"ERROR: {e}", "tokens": 0,
           "sec": int(os.environ["SEC"]), "ok": False}
print(json.dumps(rec, ensure_ascii=False))' >> "$f"
    echo "  [$tag] $i/10 ${sec}s $q"
  done
  echo "  → $f"
}

run_tag q8 A || true
run_tag q4 E || true

tmux kill-session -t "$TMUX" 2>/dev/null
echo "== 完成 =="
