---
workflow: product-tribute-video
flow: automation
storyboard: scenes.html?scene=N
message: "致敬 黄仁勋 + Spark Monitor 产品介绍（本地克隆声）"
destination: bilibili
aspect: "16:9"
language: zh-CN
audience: GPU/AI 推理开发者、B 站科技区
length: 60-75s
angle: "以「致敬 + 产品介绍」双主线：黑金主题收尾，逐条讲清四后端/多主机/趋势图/用量成本/桌面应用"
voice: "本地 CosyVoice3 零样本克隆（用户本人声音，参考 /tmp/spark_video/voice_ref.wav）"
capture_mode: synthetic-demo
assets_used:
  - assets/icon_1024_tribute.png
  - docs/video/demo.html
  - docs/video/scenes.html
---

# BRIEF — Spark Monitor 致敬特别版 宣传视频

## Intent
面向 B 站科技区的中立致敬 + 产品介绍短片。以用户本人声音做中文口播，
视觉全部走本地黑金致敬主题（demo 演示面板 + 分镜页），不露实时面板的断连状态。

> 说明：视频内出现的 GPU/用量数值均为**演示画面（示意数据）**，非实时采集；
> 致敬表述为中立致意（NVIDIA 创始人与 CEO、把 GPU 计算带进 AI 时代），不涉及任何人事变动评价。

## 叙事线（12 句口播 ≈ 60-75s）

| 句 | 口播文本 | 场景 | 视觉 |
|----|---------|------|------|
| S01 | 你好，我是 Spark Monitor 的开发者。 | scene1 | 黑金标题卡 + 图标 |
| S02 | 这是一款 GPU 推理服务器的监控与管理平台。 | scene1 | 标题卡副标题 |
| S03 | 致敬 NVIDIA 创始人与 CEO 黄仁勋——把 GPU 计算带进 AI 时代的人。 | scene2 | 致敬横幅放大卡 |
| S04 | Spark Monitor 支持 vLLM、SGLang、llama.cpp、ds4 四种推理后端。 | scene3 | 模型管理演示面板 |
| S05 | 多主机 SSH 编排，远程容器一键启停。 | scene3 | 模型行 + 操作按钮 |
| S06 | 每三秒采集一次 GPU 状态。 | scene4 | GPU 状态演示卡 |
| S07 | 指标历史与趋势图，让每一次波动都看得见。 | scene4 | SVG 折线趋势图 |
| S08 | 模型用量与成本统计，Token 与花费一目了然。 | scene5 | 用量成本表 |
| S09 | 数据面板采用 Liquid Glass 玻璃质感，黑金主题致敬经典。 | scene6 | 玻璃卡片细节 |
| S10 | 一百四十九项自动化测试，保证每一次操作安全可靠。 | scene7 | 测试徽标墙 |
| S11 | 桌面应用一键启动，监控就在身边。 | scene7 | 桌面 .app 示意 |
| S12 | 愿希望与你同行，好运常伴。 | scene8 | 收尾卡 + 致敬横幅 |

## Customizations
- 画幅 16:9（1920×1080），黑金致敬主题（复用 dashboard.html 的 tribute token 体系）。
- 口播：本地 CosyVoice3 克隆用户声音，逐句合成（每句独立 wav，便于单句重做），
  ffmpeg concat 拼接（句间 250ms 静音）。
- 转场：相邻场景间 0.5s 交叉淡化（xfade）。
- 字幕：whisper-cli 回读校对后烧硬字幕（中文，底部居中）。
- BGM（可选）：audiocpp_server :8891 ace-step-turbo 本地生成 30-40s 垫乐，混音 -12dB。

## Notes
- 「被罢免」前提未经核实，全程只写中立致意；人名一律写占位符 黄仁勋。
- 渲染管线：Chrome headless 截分镜 → ffmpeg 拼帧/转场/混音/烧字幕，全部本地，零云端依赖。
- 上传 B 站前需扫码登录（Chrome 9222 调试端口），成片为 B 站兼容参数
  （libx264 + yuv420p + aac 192k）。
