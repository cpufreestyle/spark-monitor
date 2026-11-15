#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建 spark-monitor 致敬视频（本地 ffmpeg 合成，无云端依赖）"""
import json
import os
import subprocess

VD = "/tmp/spark_video"
FRAMES = os.path.join(VD, "frames")
GAP = 0.25
FPS = 30
XF = 0.5          # 转场时长
W, H = 1920, 1080

# 分镜 -> 口播句
SCENES = [
    [1, 2],   # S1 开场
    [3],      # S2 致敬
    [4],      # S3 四后端
    [5, 6],   # S4 多主机/采集
    [7, 8],   # S5 趋势/用量
    [9],      # S6 玻璃质感
    [10, 11], # S7 测试/桌面
    [12],     # S8 收尾
]


def dur(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "csv=p=0", path])
    return float(out.strip())


def main():
    d = [dur(os.path.join(VD, "s%02d.wav" % i)) for i in range(1, 13)]

    # 每句占用的时间轴（含句后间隔）
    cues = []
    t = 0.0
    for i, di in enumerate(d, start=1):
        cues.append((i, t, t + di))
        t += di + GAP
    total = t + 2.5  # tail

    # 分镜边界
    bounds = []
    for grp in SCENES:
        bounds.append(cues[grp[-1] - 1][2] + GAP)
    bounds[-1] = total
    starts = [0.0] + bounds[:-1]
    sdur = [round(bounds[k] - starts[k], 3) for k in range(len(bounds))]

    # 音频 + 分镜清单给后续步骤用
    meta = {"total": round(total, 3), "scene_dur": sdur,
            "cues": [{"id": i, "start": round(a, 3), "end": round(b, 3)}
                     for i, a, b in cues]}
    with open(os.path.join(VD, "timeline.json"), "w") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)

    # 拼接过滤图
    parts = []
    for k in range(len(SCENES)):
        if k % 2 == 0:
            z = "min(1+0.00034*on,1.085)"
        else:
            z = "max(1.085-0.00034*on,1.0)"
        parts.append(
            "[%d:v]scale=2400:1350,setsar=1,"
            "zoompan=z='%s':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            ":s=%dx%d:fps=%d,format=yuv420p[v%d]" % (k, z, W, H, FPS, k))

    # 交叉淡入淡出链
    cur = "v0"
    acc = sdur[0]
    for k in range(1, len(SCENES)):
        off = round(acc - XF, 3)
        parts.append("[%s][v%d]xfade=transition=fade:duration=%s:offset=%s[x%d]"
                     % (cur, k, XF, off, k))
        acc = round(acc + sdur[k], 3)
        cur = "x%d" % k

    # 首尾黑场过渡 + 结尾淡出
    parts.append("[%s]fade=t=in:st=0:d=0.7,fade=t=out:st=%.2f:d=1.3,"
                 "format=yuv420p[vout]"
                 % (cur, total - 1.35))

    # 音频：响度归一 + 首尾淡入淡出
    parts.append("[8:a]loudnorm=I=-16:TP=-1.5:LRA=11,"
                 "afade=t=in:st=0:d=0.3,afade=t=out:st=%.2f:d=1.3[aout]"
                 % (total - 1.4))

    script = ";\n".join(parts)
    with open(os.path.join(VD, "filter.txt"), "w") as f:
        f.write(script + "\n")

    cmd = ["ffmpeg", "-v", "warning", "-y"]
    for k in range(len(SCENES)):
        cmd += ["-loop", "1", "-framerate", str(FPS),
                "-t", "%.3f" % (sdur[k] + (XF if k > 0 else 0)),
                "-i", os.path.join(FRAMES, "s%d.png" % (k + 1))]
    cmd += ["-i", os.path.join(VD, "voice_full.wav")]
    cmd += ["-filter_complex", script,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-profile:v", "high", "-level", "4.1",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart", "-shortest",
            os.path.join(VD, "silent.mp4")]
    print("scene durations:", sdur, "total:", total)
    subprocess.check_call(cmd)
    print("OK ->", os.path.join(VD, "silent.mp4"))


if __name__ == "__main__":
    main()
