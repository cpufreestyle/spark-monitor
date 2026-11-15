#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
make_tribute_icon.py — 生成 Spark Monitor 致敬特别版图标（黑金主题 · v3 特别版）

设计说明（中立致意，纯视觉层，与标准版 v4 同构图、仅换黑金配色）:
  - squircle 圆角 22.37%（与标准版一致，保证桌面上两个图标并排协调）
  - 纯黑渐变底（顶部 RGB 13,11,9 -> 底部 0,0,0）+ 极弱的中心暖金光晕
  - 极光椭圆 alpha 压到 12~15，只给纵深、不破坏「全黑」观感
  - 中央 GPU 芯片放大到图标 53% 宽: 近黑填充 + 金色描边
  - 7 柱 pill 形波形（占芯片内高 76%，整体垂直居中），金色渐变
  - 中柱最高最亮，柔光改为径向椭圆（power=2.4），垫在柱体之下，避免方形灰晕
  - 芯片左右两侧金色引脚; 右上金色状态灯（径向柔光）; 左上两粒四角星火花（好运寓意）
  - 4x 超采样抗锯齿，内圈金色 rim light 提升黑底上的辨识度
输出:
  assets/SparkMonitorTribute.iconset/   (10 个 png)
  assets/SparkMonitorTribute.icns      (iconutil 生成)
  assets/icon_1024_tribute.png         (母图)
用法: python3 scripts/make_tribute_icon.py
依赖: Pillow (系统 python3 自带); iconutil (macOS 自带)
"""
import glob
import math
import os
import subprocess
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICONSET_DIR = os.path.join(REPO, "assets", "SparkMonitorTribute.iconset")
MASTER_PNG = os.path.join(REPO, "assets", "icon_1024_tribute.png")
ICNS = os.path.join(REPO, "assets", "SparkMonitorTribute.icns")

SIDE = 1024
SS = 4  # 超采样抗锯齿
W = H = SIDE * SS

# ---- 黑金调色板 ----
GOLD_HI = (255, 244, 214)    # 高光金（柱顶）
GOLD = (240, 197, 90)        # 主金
GOLD_DEEP = (150, 110, 24)   # 暗金（柱底）
GOLD_LINE = (216, 180, 96)   # 描边金
CENTER_TOP = (255, 250, 226)  # 中柱顶（更亮）
CENTER_BOT = (255, 205, 66)   # 中柱底
BG_TOP = (13, 11, 9)         # 基底顶部微暖黑（几乎纯黑）
BG_BOTTOM = (0, 0, 0)        # 基底底部纯黑
AURORA = (96, 76, 34)        # 极光暗金（alpha 极低）
CHIP_TOP = (22, 18, 11)      # 芯片顶
CHIP_BOTTOM = (5, 5, 7)      # 芯片底

# 7 柱波形高度（相对 max_h），中柱最高
# v3 特别版：在 v2 基础上加「芯片外细金环（左右留缺口避开引脚）」
# +「左上斜向金属反光」+ 波形再放大一档，让它一望即知是特别版
BAR_HEIGHTS = [0.32, 0.55, 0.76, 1.00, 0.74, 0.46, 0.26]


def fx(v):
    """比例(0~1) -> 超采样像素"""
    return int(round(v * W))


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def vgrad(w, h, top, bottom):
    """垂直渐变 RGB 图"""
    col = Image.new("RGB", (1, h))
    d = ImageDraw.Draw(col)
    for y in range(h):
        d.point((0, y), fill=lerp(top, bottom, y / max(h - 1, 1)))
    return col.resize((w, h))


def soft_glow(size, color, peak_alpha, power=2.0):
    """椭圆径向柔光: radial_gradient 非均匀 resize 成椭圆 + 幂衰减

    注意: Image.radial_gradient 的 255 在四角、不在边中点；
    直接幂衰减会让矩形边界残留 ~50 的 alpha，黑底上呈现可见方形光斑。
    这里先把值按 sqrt(2) 拉伸，使边中点也到 255，alpha 在边界归零。
    """
    g = Image.radial_gradient("L")  # 中心 0 -> 边缘 255
    g = g.resize(size, Image.BICUBIC)
    g = g.point(lambda v: min(255, int(v * 1.4143)))
    alpha = g.point(lambda v: int(peak_alpha * (1.0 - v / 255.0) ** power))
    layer = Image.new("RGBA", size, color + (0,))
    layer.putalpha(alpha)  # 新层无内部 alpha, putalpha 安全
    return layer


def rounded_mask(size, radius):
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=255)
    return m


def at(base_img, layer, fxc, fyc):
    """把 layer 按其中心放到 base 的 (fxc, fyc) 比例位置并合成"""
    full = Image.new("RGBA", base_img.size, (0, 0, 0, 0))
    x = int(round(fxc * W)) - layer.width // 2
    y = int(round(fyc * H)) - layer.height // 2
    full.alpha_composite(layer, (x, y))
    return Image.alpha_composite(base_img, full)


def bar_image(w, h, top, bottom):
    """pill 形柱体: 垂直渐变 + 胶囊圆角"""
    grad = vgrad(w, h, top, bottom).convert("RGBA")
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], radius=w // 2, fill=255)
    grad.putalpha(m)  # 新层无内部 alpha, putalpha 安全
    return grad


def sparkle(size, color, alpha):
    """四角星火花"""
    s = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(s)
    c = size / 2.0
    r = size * 0.5
    ri = r * 0.24
    pts = []
    for k in range(8):
        ang = -math.pi / 2 + k * math.pi / 4
        rr = r if k % 2 == 0 else ri
        pts.append((c + rr * math.cos(ang), c + rr * math.sin(ang)))
    d.polygon(pts, fill=color + (alpha,))
    return s


def build_master():
    # 1) 基底: 纯黑垂直渐变 + 中心极弱提亮（保证背景各通道 <= 20）
    img = vgrad(W, H, BG_TOP, BG_BOTTOM).convert("RGBA")
    img = Image.alpha_composite(
        img, soft_glow((W, H), (58, 46, 20), 40, power=1.6))

    # 2) 极光椭圆（上/下），重模糊出层次; alpha 压到 12~15 只给纵深
    for cy, rx, ry, a in ((0.10, 0.44, 0.24, 15), (0.94, 0.46, 0.26, 12)):
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(lay).ellipse(
            [fx(0.5 - rx), fx(cy - ry), fx(0.5 + rx), fx(cy + ry)], fill=AURORA + (a,))
        lay = lay.filter(ImageFilter.GaussianBlur(fx(0.05)))
        img = Image.alpha_composite(img, lay)

    # 2b) v3 致敬金环：芯片外一圈细金环，左右各留缺口（避开引脚），奖章/加冕意象
    halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    hd = ImageDraw.Draw(halo)
    hb = [fx(0.150), fx(0.180), fx(0.850), fx(0.820)]
    for a0, a1 in ((20, 160), (200, 340)):  # 下弧 + 上弧，左右留空
        hd.arc(hb, a0, a1, fill=GOLD_LINE + (92,), width=fx(0.0050))
    halo = halo.filter(ImageFilter.GaussianBlur(fx(0.0014)))
    img = Image.alpha_composite(img, halo)

    # 3) GPU 芯片（放大到图标 53% 宽，近黑填充 + 金色描边）
    cx0, cy0, cx1, cy1 = 0.235, 0.265, 0.765, 0.735
    cw, ch = cx1 - cx0, cy1 - cy0
    chip = vgrad(fx(cw), fx(ch), CHIP_TOP, CHIP_BOTTOM).convert("RGBA")
    chip.putalpha(rounded_mask((fx(cw), fx(ch)), fx(cw * 0.14)))
    img = at(img, chip, 0.5, (cy0 + cy1) / 2)
    border = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        [fx(cx0), fx(cy0), fx(cx1), fx(cy1)], radius=fx(cw * 0.14),
        outline=GOLD_LINE + (150,), width=fx(0.0055))
    img = Image.alpha_composite(img, border)

    # 4) 七柱波形（统一垂直中心，整体更大）
    pad_x = cw * 0.05
    inner_w = cw - 2 * pad_x
    slot = inner_w / 7.0
    bw = slot * 0.64
    max_h = ch * 0.80
    base_y = cy0 + ch * 0.12 + max_h / 2.0  # 波组统一垂直中心
    bw_px = int(bw * W)

    # 4a) 中柱径向柔光（先垫在柱体之下）
    center_h = max_h * BAR_HEIGHTS[3]
    glow = soft_glow((int(bw_px * 3.0), int(fx(center_h) * 1.15)),
                     (255, 214, 96), 118, power=2.4)
    img = at(img, glow, 0.5, base_y)

    # 4b) 七柱本体
    bars = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for i, hf in enumerate(BAR_HEIGHTS):
        bh = fx(max_h * hf)
        cx = cx0 + pad_x + slot * (i + 0.5)
        top, bot = (CENTER_TOP, CENTER_BOT) if i == 3 else (GOLD_HI, GOLD_DEEP)
        b = bar_image(bw_px, bh, top, bot)
        bars = at(bars, b, cx, base_y)
    img = Image.alpha_composite(img, bars)

    # 5) 左右金色引脚
    for side in (-1, 1):
        for fy in (cy0 + ch * 0.32, cy0 + ch * 0.68):
            pw, ph = fx(0.042), fx(0.030)
            pin = Image.new("RGBA", (pw, ph), GOLD + (135,))
            pin.putalpha(ImageChops.multiply(
                pin.split()[3], rounded_mask((pw, ph), ph // 2)))
            img = at(img, pin, 0.5 + side * (cw / 2 + 0.048), fy)

    # 6) 右上状态灯（径向柔光 + 亮核）
    img = at(img, soft_glow((fx(0.15), fx(0.15)), (255, 214, 96), 108, power=1.8),
             0.815, 0.185)
    core = Image.new("RGBA", (fx(0.05), fx(0.05)), (0, 0, 0, 0))
    ImageDraw.Draw(core).ellipse([0, 0, fx(0.05) - 1, fx(0.05) - 1], fill=(255, 216, 96, 235))
    img = at(img, core, 0.815, 0.185)

    # 7) 左上两粒火花（好运寓意）
    img = at(img, sparkle(fx(0.042), GOLD_HI, 215), 0.215, 0.205)
    img = at(img, sparkle(fx(0.022), GOLD, 160), 0.285, 0.145)

    # 8) squircle 裁剪（乘算保留辉光内部 alpha，仅切掉圆角外区域）
    sq = rounded_mask((W, H), fx(0.2237))
    img.putalpha(ImageChops.multiply(img.split()[3], sq))

    # 9) 内圈金色 rim light，黑底上更挺括
    rim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle(
        [fx(0.006), fx(0.006), fx(0.994), fx(0.994)], radius=fx(0.2237),
        outline=GOLD_LINE + (70,), width=fx(0.005))
    rim.putalpha(ImageChops.multiply(rim.split()[3], sq))
    img = Image.alpha_composite(img, rim)

    # 10) v3 左上斜向金属反光（很淡，只提质感，不改「全黑」基调）
    sheen = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).polygon(
        [(0, 0), (fx(0.72), 0), (0, fx(0.72))], fill=(255, 248, 226, 24))
    sheen = sheen.filter(ImageFilter.GaussianBlur(fx(0.10)))
    sheen.putalpha(ImageChops.multiply(sheen.split()[3], sq))
    img = Image.alpha_composite(img, sheen)

    return img.resize((SIDE, SIDE), Image.LANCZOS)


ICONSET_MAP = {
    "icon_16x16.png": 16, "icon_16x16@2x.png": 32,
    "icon_32x32.png": 32, "icon_32x32@2x.png": 64,
    "icon_128x128.png": 128, "icon_128x128@2x.png": 256,
    "icon_256x256.png": 256, "icon_256x256@2x.png": 512,
    "icon_512x512.png": 512, "icon_512x512@2x.png": 1024,
}


def main():
    master = build_master()
    master.save(MASTER_PNG)
    print("master:", MASTER_PNG, master.size)

    os.makedirs(ICONSET_DIR, exist_ok=True)
    for old in glob.glob(os.path.join(ICONSET_DIR, "*.png")):
        os.remove(old)  # 清掉历史尺寸残留
    for name, px in ICONSET_MAP.items():
        master.resize((px, px), Image.LANCZOS).save(os.path.join(ICONSET_DIR, name))
    print("iconset:", ICONSET_DIR, len(ICONSET_MAP), "files")

    r = subprocess.run(["iconutil", "-c", "icns", ICONSET_DIR, "-o", ICNS],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("iconutil failed:", r.stderr.strip(), file=sys.stderr)
        return 1
    print("icns:", ICNS, os.path.getsize(ICNS), "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
