#!/usr/bin/env python3
"""字幕烧录 v2：只在底部 240px 条带做 overlay，最后 vstack 回 1080p。

全屏 12 层 overlay 在 1920x1080 上单帧代价过高（实测 16 分钟未完成），
改为先把画面切成「顶部 840px」与「底部 240px」，overlay 只作用在 240p 条带上，
合成后再 vstack，像素量降到原来的 1/4.5。
"""
import json
import subprocess

BASE = "/tmp/spark_video"
BAND_H = 240

with open(f"{BASE}/timeline.json", encoding="utf-8") as f:
    cues = json.load(f)["cues"]
assert len(cues) == 12

cmd = ["ffmpeg", "-y", "-i", f"{BASE}/silent.mp4"]
for i in range(1, 13):
    cmd += ["-loop", "1", "-framerate", "30", "-i", f"{BASE}/subs/sub{i:02d}.png"]

parts = [
    "[0:v]crop=1920:840:0:0[top]",
    "[0:v]crop=1920:%d:0:840[bot0]" % BAND_H,
]
prev = "bot0"
for idx, cue in enumerate(cues):
    n = idx + 1
    label = f"b{n}"
    parts.append(
        "[%s][%d:v]overlay=0:0:enable='between(t,%.2f,%.2f)'[%s]"
        % (prev, n, cue["start"], cue["end"], label)
    )
    prev = label
parts.append("[top][%s]vstack=inputs=2[v]" % prev)  # 顶部在上、条带在下

cmd += [
    "-filter_complex", ";".join(parts),
    "-map", "[v]", "-map", "0:a",
    "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
    "-profile:v", "high", "-level", "4.1", "-pix_fmt", "yuv420p", "-r", "30",
    "-t", "74.60",
    "-c:a", "copy", "-movflags", "+faststart",
    f"{BASE}/final.mp4",
]

print("graph parts:", len(parts))
subprocess.run(cmd, check=True)
print("DONE")
