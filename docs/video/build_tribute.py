#!/usr/bin/env python3
"""致敬宣传片的「新增片段」构建脚本（Pillow 画分镜 + ffmpeg 合成）。

两种模式：
  standalone  只用 3 张新增分镜 + 片头片尾，产出独立短片（62s）
  insert      完整保留 v2 原片，把新增分镜插到对应章节之后（100.7s）

素材全部走仓库相对路径（docs/video/assets/），不依赖 /tmp。
依赖：Pillow（系统 python3）、ffmpeg。
"""
from pathlib import Path
import argparse
import subprocess

from PIL import Image, ImageDraw, ImageFont, ImageOps

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
V2 = HERE / "SparkMonitor-tribute-v2.mp4"
FONT = "/System/Library/Fonts/Hiragino Sans GB.ttc"
GOLD = (212, 175, 55)
PAPER = (244, 239, 228)
INK = (7, 7, 8)


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT, size, index=0)


def background() -> Image.Image:
    image = Image.new("RGB", (1920, 1080), INK)
    draw = ImageDraw.Draw(image)
    for offset in range(0, 1080, 4):
        shade = int(10 * (1 - offset / 1080))
        draw.line([(0, offset), (1920, offset)], fill=(shade, shade, shade))
    draw.ellipse((-400, -500, 1100, 700), fill=(18, 15, 9))
    draw.ellipse((1100, 500, 2300, 1600), fill=(14, 12, 8))
    return image


def centered(draw: ImageDraw.ImageDraw, text: str, top: int, size: int, fill=PAPER) -> int:
    face = font(size)
    box = draw.textbbox((0, 0), text, font=face)
    left = (1920 - (box[2] - box[0])) // 2
    draw.text((left, top), text, font=face, fill=fill)
    return top + (box[3] - box[1]) + 4


def card(image: Image.Image, box, title: str, lines, accent=GOLD) -> None:
    draw = ImageDraw.Draw(image)
    left, top, right, bottom = box
    draw.rounded_rectangle(box, radius=28, fill=(18, 16, 13), outline=(90, 72, 28), width=3)
    draw.rounded_rectangle((left, top, right, top + 10), radius=4, fill=accent)
    draw.text((left + 34, top + 26), title, font=font(42), fill=PAPER)
    cursor = top + 92
    for line in lines:
        draw.text((left + 38, cursor), line, font=font(30), fill=(200, 193, 178))
        cursor += 46


def fit_image(image: Image.Image, path: Path, box) -> None:
    left, top, right, bottom = box
    source = Image.open(path).convert("RGB")
    width, height = right - left, bottom - top
    scale = min(width / source.width, height / source.height)
    size = (int(source.width * scale), int(source.height * scale))
    source = source.resize(size, Image.Resampling.LANCZOS)
    image.paste(source, (left + (width - size[0]) // 2, top + (height - size[1]) // 2))
    ImageDraw.Draw(image).rounded_rectangle(box, radius=20, outline=GOLD, width=3)


def heading(image: Image.Image, title: str, subtitle: str) -> None:
    draw = ImageDraw.Draw(image)
    draw.text((100, 70), title, font=font(58), fill=(247, 224, 160))
    draw.text((100, 140), subtitle, font=font(30), fill=PAPER)


def build_frames(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    icon = Image.open(ASSETS.parents[2] / "assets" / "icon_1024_tribute.png").convert("RGBA")
    paths = {}

    image = background()
    image.paste(icon.resize((250, 250), Image.Resampling.LANCZOS), (835, 150),
                icon.resize((250, 250), Image.Resampling.LANCZOS))
    draw = ImageDraw.Draw(image)
    centered(draw, "Spark Monitor", 430, 96, fill=(247, 224, 160))
    centered(draw, "致敬特别版 · 新增片段", 560, 42)
    centered(draw, "Kindle 面板 · Inkling2 部署 · NVIDIA 双认证", 640, 32, fill=(180, 172, 154))
    paths["title"] = out_dir / "s1.png"
    image.save(paths["title"])

    image = background()
    heading(image, "Kindle 面板", "e-ink 一屏运维值班台，实时采集与离线降级")
    fit_image(image, ASSETS / "kindle-panel.png", (140, 210, 1000, 1010))
    card(image, (1060, 210, 1820, 1010), "已接入", [
        "• /panel.html 服务端渲染",
        "• CPU / GPU / RAM / DISK 波形",
        "• DGX 状态一行三数",
        "• Kindle 真机截图已验证",
        "• 修复行高，避免一屏溢出",
        "• 仓库：kindle-mac-panel",
    ])
    paths["kindle"] = out_dir / "s2.png"
    image.save(paths["kindle"])

    image = background()
    heading(image, "Inkling2 部署", "Thinking Machines 的 Inkling-2-Mini 推理服务部署")
    card(image, (110, 210, 930, 1010), "模型权重", [
        "• thinkingmachines / Inkling-2-Mini",
        "• 26.4B MoE · 5.4B 激活",
        "• NVFP4 + MXFP8 混合精度",
        "• 原生 1M 上下文 · 图文输入",
        "• ModelScope 镜像下载",
        "• 权重 19.5GB，已下载完成",
    ])
    card(image, (990, 210, 1810, 1010), "部署配方（DGX Spark）", [
        "• TP1 / EP1 · FA4 attention",
        "• mem-fraction-static 0.45",
        "• reasoning-parser inkling",
        "• tool-call-parser inkling2",
        "• 权重已就位",
        "• 待引擎支持 inkling2_loop",
    ], accent=(120, 200, 140))
    paths["inkling"] = out_dir / "s3.png"
    image.save(paths["inkling"])

    image = background()
    heading(image, "NVIDIA 双认证", "AI Infrastructure · RAG 智能体入门")
    fit_image(image, ASSETS / "nvidia-certificates.png", (180, 200, 940, 1020))
    card(image, (1000, 210, 1810, 1010), "两张证书", [
        "• Certified Associate",
        "• AI Infrastructure and Operations",
        "• Certificate of Competency",
        "• 大语言模型 — RAG 智能体入门",
        "• 签发：Howard Wright，VP NVIDIA",
        "• 学习、部署与运维继续同行",
    ], accent=(140, 210, 70))
    paths["cert"] = out_dir / "s4.png"
    image.save(paths["cert"])

    image = background()
    image.paste(icon.resize((180, 180), Image.Resampling.LANCZOS), (870, 120),
                icon.resize((180, 180), Image.Resampling.LANCZOS))
    draw = ImageDraw.Draw(image)
    centered(draw, "谢谢观看", 360, 110, fill=(247, 224, 160))
    centered(draw, "愿希望与你同行，好运常伴", 520, 42)
    centered(draw, "源码：gitee.com/cpufreestyle/spark-monitor-public", 620, 30, fill=(180, 172, 154))
    centered(draw, "Kindle：github.com/cpufreestyle/kindle-mac-panel", 680, 30, fill=(180, 172, 154))
    paths["outro"] = out_dir / "s5.png"
    image.save(paths["outro"])
    return paths


def run(command: list) -> None:
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def still_clip(png: Path, seconds: float, out: Path) -> None:
    run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-i", str(png),
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", f"{seconds:.3f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
         "-r", "30", "-c:a", "aac", "-b:a", "160k", "-shortest", str(out)])


def source_clip(start: float, end: float, out: Path) -> None:
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", str(V2), "-t", f"{end - start:.3f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30",
         "-c:a", "aac", "-ar", "48000", "-ac", "1", "-b:a", "160k", str(out)])


def build_standalone(frames: dict, work: Path, out: Path) -> None:
    order = [("title", 8), ("kindle", 16), ("inkling", 16), ("cert", 16), ("outro", 6)]
    listing = work / "standalone.txt"
    listing.write_text("".join(f"file '{frames[name]}'\nduration {seconds}\n" for name, seconds in order)
                       + f"file '{frames['outro']}'\n", encoding="utf-8")
    silent = work / "standalone_silent.mp4"
    total = sum(seconds for _, seconds in order)
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
         "-t", f"{total}", str(silent)])
    run(["ffmpeg", "-y", "-v", "error", "-i", str(silent), "-i", str(V2),
         "-filter_complex", f"[1:a]atrim=0:{total},afade=t=out:st={total - 3}:d=3[a]",
         "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
         "-movflags", "+faststart", str(out)])


def build_insert(frames: dict, work: Path, out: Path) -> None:
    # 原片 0-74.6s 全部保留；三张分镜插在对应章节之后
    segments = [
        ("orig1", lambda path: source_clip(0.0, 17.83, path)),
        ("cert", lambda path: still_clip(frames["cert"], 8.0, path)),
        ("orig2", lambda path: source_clip(17.83, 29.48, path)),
        ("inkling", lambda path: still_clip(frames["inkling"], 10.0, path)),
        ("orig3", lambda path: source_clip(29.48, 67.15, path)),
        ("kindle", lambda path: still_clip(frames["kindle"], 8.0, path)),
        ("orig4", lambda path: source_clip(67.15, 74.6, path)),
    ]
    clips = []
    for name, make in segments:
        clip = work / f"{name}.mp4"
        make(clip)
        clips.append(clip)
    listing = work / "insert.txt"
    listing.write_text("".join(f"file '{clip}'\n" for clip in clips), encoding="utf-8")
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-c", "copy", "-movflags", "+faststart", str(out)])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("standalone", "insert"), default="insert")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    work = Path("/tmp/spark_video_build")
    work.mkdir(parents=True, exist_ok=True)
    frames = build_frames(work / "frames")
    out = args.out or HERE / ("SparkMonitor-tribute-insert.mp4" if args.mode == "insert"
                              else "SparkMonitor-tribute-standalone.mp4")
    if args.mode == "insert":
        build_insert(frames, work, out)
    else:
        build_standalone(frames, work, out)
    print(f"完成：{out}（{out.stat().st_size / 1e6:.1f}MB）")


if __name__ == "__main__":
    main()
