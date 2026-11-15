#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 12 句字幕预渲染成透明 PNG 条带。

背景：本机 ffmpeg 9.0.2（Homebrew 构建）没有 libass / freetype，
`ass=` 与 `subtitles=` 滤镜都不存在，因此改用 Pillow 预渲染 + overlay 烧录。
每条 PNG 只覆盖画面底部字幕区（1920x240，对应 y=840），减少合成开销。
"""
import json
import pathlib

from PIL import Image, ImageDraw, ImageFilter, ImageFont

BASE = pathlib.Path("/tmp/spark_video")
REPO = pathlib.Path("/Users/a1-6/AI Shared/repo/spark-monitor")
OUT = BASE / "subs"

W = 1920
BAND_TOP = 840
BAND_H = 240
BOTTOM_MARGIN = 64          # 相对整帧底部（1080）的留白
FONT_PATH = "/System/Library/Fonts/Hiragino Sans GB.ttc"
FONT_INDEX = 0
FONT_SIZE = 46
LINE_GAP = 16
OUTLINE_WIDTH = 3
SHADOW_OFFSET = (0, 4)
SHADOW_BLUR = 6
SHADOW_ALPHA = 165

# 长句手动断行，视觉宽度控制在 ~1500px 内
LINE_BREAKS = {
    "s03": ("致敬 黄仁勋，英伟达创始人兼首席执行官，",
            "把 GPU 计算带进 AI 时代的人。"),
    "s04": ("Spark Monitor 支持 vLLM、SGLang、",
            "llama.cpp 和 ds4 四种推理后端。"),
    "s10": ("一百四十九项自动化测试，",
            "保证每一次操作安全可靠。"),
}


def load_cues():
    """读取口播稿与时间轴，返回 [(id, start, end, [行...]), ...]"""
    script = json.loads((REPO / "docs/video/script.json").read_text(encoding="utf-8"))
    timeline = json.loads((BASE / "timeline.json").read_text(encoding="utf-8"))
    cues = timeline["cues"]
    out = []
    for idx, line in enumerate(script["lines"]):
        cue = cues[idx]
        lid = line["id"]
        if lid in LINE_BREAKS:
            rows = list(LINE_BREAKS[lid])
        else:
            rows = [line["text"]]
        out.append((lid, float(cue["start"]), float(cue["end"]), rows))
    return out


def render(cue, font):
    """渲染单条字幕条带为 RGBA 图像"""
    _, _, _, rows = cue
    line_h = FONT_SIZE + LINE_GAP
    block_h = line_h * len(rows) - LINE_GAP
    top = BAND_H - BOTTOM_MARGIN - block_h

    # 阴影层：同样文字下移，做高斯模糊后叠在最底
    shadow = Image.new("RGBA", (W, BAND_H), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    for i, text in enumerate(rows):
        tw = sdraw.textlength(text, font=font)
        x = (W - tw) / 2
        y = top + i * line_h + SHADOW_OFFSET[1]
        sdraw.text((x, y), text, font=font, fill=(0, 0, 0, SHADOW_ALPHA))
    shadow = shadow.filter(ImageFilter.GaussianBlur(SHADOW_BLUR))

    body = Image.new("RGBA", (W, BAND_H), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(body)
    for i, text in enumerate(rows):
        tw = bdraw.textlength(text, font=font)
        x = (W - tw) / 2
        y = top + i * line_h
        # 深黑描边压住亮背景，再填纯白，保证 4K 缩放下依然锐利
        bdraw.text((x, y), text, font=font, fill=(255, 255, 255, 255),
                   stroke_width=OUTLINE_WIDTH, stroke_fill=(10, 4, 16, 240))

    return Image.alpha_composite(shadow, body)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    font = ImageFont.truetype(FONT_PATH, FONT_SIZE, index=FONT_INDEX)
    cues = load_cues()
    for n, cue in enumerate(cues, start=1):
        img = render(cue, font)
        path = OUT / ("sub%02d.png" % n)
        img.save(path)
        bbox = img.getbbox()
        print("%-3d %-5s %6.2f-%6.2f  bbox=%s  %s" % (
            n, cue[0], cue[1], cue[2], bbox, path.name))
    print("字体=%s 条带=%dx%d 落地=%d 张" % (font.getname(), W, BAND_H, len(cues)))


if __name__ == "__main__":
    main()
