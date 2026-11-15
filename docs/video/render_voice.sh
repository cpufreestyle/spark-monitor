#!/usr/bin/env bash
# 逐句本地语音克隆渲染。使用 CosyVoice3 zero-shot，参考音频为本人录音。
# 注意：cosyvoice3 不接受 --language 参数，传了会报 unknown request option。
set -u

CLI="/Users/a1-6/Documents/Codex/2026-11-10/zhe/work/ace-step/audio.cpp/build/macos-metal-release/bin/audiocpp_cli"
MODEL="/Users/a1-6/Library/Application Support/audiocpp/models/CosyVoice3-GGUF/cosyvoice3-q8_0.gguf"
REF="/tmp/spark_video/voice_ref.wav"
REFTEXT="春天的花開得很慢,秋天的葉子落得很快,時間就這樣一點一點的過去了,我做過很多小工具,有的確一直留在電腦裡"
OUT="/tmp/spark_video"

lines=(
"s01|你好，我是 Spark Monitor 的开发者。"
"s02|这是一款 GPU 推理服务器的监控与管理平台。"
"s03|致敬 黄仁勋，英伟达创始人兼首席执行官，把 GPU 计算带进 AI 时代的人。"
"s04|Spark Monitor 支持 vLLM、SGLang、llama.cpp 和 ds4 四种推理后端。"
"s05|多主机 SSH 编排，远程容器一键启停。"
"s06|每三秒采集一次 GPU 状态。"
"s07|指标历史与趋势图，让每一次波动都看得见。"
"s08|模型用量与成本统计，Token 与花费一目了然。"
"s09|面板采用 Liquid Glass 玻璃质感，黑金主题致敬经典。"
"s10|一百四十九项自动化测试，保证每一次操作安全可靠。"
"s11|桌面应用一键启动，监控就在身边。"
"s12|愿希望与你同行，好运常伴。"
)

for item in "${lines[@]}"; do
  id="${item%%|*}"
  text="${item#*|}"
  if [ -s "$OUT/$id.wav" ]; then
    echo "[skip] $id 已存在"
    continue
  fi
  echo "[tts] $id $text"
  "$CLI" --task clon --family cosyvoice3 --model "$MODEL" --backend metal \
    --text "$text" --voice-ref "$REF" --reference-text "$REFTEXT" \
    --request-option template_name=zero_shot \
    --out "$OUT/$id.wav" --log-file "$OUT/$id.log" 2>&1 | tail -3
  if [ -s "$OUT/$id.wav" ]; then
    dur=$(/usr/bin/ffprobe -v error -show_entries format=duration -of csv=p=0 "$OUT/$id.wav")
    echo "[ok] $id ${dur}s"
  else
    echo "[fail] $id"
  fi
done
echo "[done] all"
