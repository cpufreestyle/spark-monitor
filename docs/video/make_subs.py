#!/usr/bin/env python3
"""生成与口播严格对齐的字幕（ASS + SRT）。

时间轴取自 timeline.json 的 cues（每句 start/end），文本取自 docs/video/script.json。
字幕样式：1920x1080 画布、PingFang SC 46px、白字 + 深黑描边 + 柔阴影，贴合黑金主题。
"""
import json
import pathlib

BASE = pathlib.Path("/tmp/spark_video")
REPO = pathlib.Path("/Users/a1-6/AI Shared/repo/spark-monitor")

# 长句手动断行（视觉宽度控制在 ~1500px 内）
LINE_BREAKS = {
    "s04": ("Spark Monitor 支持 vLLM、SGLang、", "llama.cpp 和 ds4 四种推理后端。"),
    "s03": ("致敬 黄仁勋，英伟达创始人兼首席执行官，", "把 GPU 计算带进 AI 时代的人。"),
    "s10": ("一百四十九项自动化测试，", "保证每一次操作安全可靠。"),
}


def hhmmss(sec: float) -> str:
    """ASS 时间戳 H:MM:SS.cc"""
    if sec < 0:
        sec = 0.0
    cs = int(round(sec * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, c = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


def srt_ts(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def main() -> None:
    script = json.loads((REPO / "docs/video/script.json").read_text(encoding="utf-8"))
    timeline = json.loads((BASE / "timeline.json").read_text(encoding="utf-8"))
    lines = script["lines"]
    cues = {c["id"]: c for c in timeline["cues"]}

    header = """[Script Info]
; Spark Monitor 致敬特别版 — 中文字幕
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,PingFang SC,46,&H00FFFFFF,&H000000FF,&H00100A04,&H96000000,0,0,0,0,100,100,1.5,0,1,2.8,1.8,2,120,120,64,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    ass_lines = []
    srt_blocks = []
    for idx, line in enumerate(lines, start=1):
        lid = line["id"]
        cue = cues[idx]
        start, end = float(cue["start"]), float(cue["end"])
        if lid in LINE_BREAKS:
            a, b = LINE_BREAKS[lid]
            ass_text = f"{a}\\N{b}"
            srt_text = f"{a}\n{b}"
        else:
            ass_text = line["text"]
            srt_text = line["text"]
        ass_lines.append(
            f"Dialogue: 0,{hhmmss(start)},{hhmmss(end)},Main,,0,0,0,,{{\\fad(180,180)}}{ass_text}"
        )
        srt_blocks.append(f"{idx}\n{srt_ts(start)} --> {srt_ts(end)}\n{srt_text}\n")

    (BASE / "subs.ass").write_text(header + "\n".join(ass_lines) + "\n", encoding="utf-8")
    (BASE / "subs.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
    print(f"ASS lines={len(ass_lines)} SRT cues={len(srt_blocks)} last_end={cues[len(lines)]['end']}s")


if __name__ == "__main__":
    main()
