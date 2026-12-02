#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sr_train_v2.py — 2× 神经超分训练（v2：真实降质管线，修 v1 的核心问题）

v1 教训:
  1. 用「纯双三次下采样」造 LR → 双三次上采样几乎无损（54 dB），神经网络必输
  2. 训练降质带噪/模糊，推理输入却干净 → 模型把干净输入也磨糊
  3. L1 对带噪目标 → 中位数解 → 对比度下降
  4. 视频暗帧过多 → 模型整体偏暗
v2 对策:
  - 降质管线同时包含：随机模糊核 + 随机噪点 + 随机下采样方式 + JPEG 压缩
    （这些是双三次无法逆转的失真，神经网络才有施展空间）
  - 训练与评估使用**同一套降质**，公平对比
  - 损失: L1 + SSIM 项（保结构/对比度，抑制发灰）
  - 数据: 过滤平均亮度过低的暗帧
  - 评估: 同时报 vs 退化输入的 bicubic 基线（这才是真实对比）

用法（容器内）:
  python3 sr_train_v2.py --frames /data/frames --out /data/sr_out_v2 \
      --iters 20000 --batch 8
"""
import argparse
import io
import os
import random
import time

import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image

IMG_EXTS = (".jpg", ".jpeg", ".png")


class SRVGGNetCompact(nn.Module):
    def __init__(self, num_in_ch=3, num_out_ch=3, num_feat=64, num_conv=16, upscale=2):
        super().__init__()
        body = [nn.Conv2d(num_in_ch, num_feat, 3, 1, 1), nn.PReLU(num_parameters=num_feat)]
        for _ in range(num_conv):
            body.append(nn.Conv2d(num_feat, num_feat, 3, 1, 1))
            body.append(nn.PReLU(num_parameters=num_feat))
        body.append(nn.Conv2d(num_feat, num_out_ch * upscale * upscale, 3, 1, 1))
        self.body = nn.Sequential(*body)
        self.upsampler = nn.PixelShuffle(upscale)

    def forward(self, x):
        return self.upsampler(self.body(x))


def list_frames(root: str):
    root_real = os.path.realpath(root)
    if not os.path.isdir(root_real):
        raise SystemExit(f"目录不存在: {root}")
    out = []
    for n in sorted(os.listdir(root_real)):
        if not n.lower().endswith(IMG_EXTS):
            continue
        p = os.path.realpath(os.path.join(root_real, n))
        if p.startswith(root_real + os.sep) and os.path.isfile(p):
            out.append(p)
    return out


def gaussian_blur(x: torch.Tensor, sigma: float) -> torch.Tensor:
    """可微不可微无所谓（只用于造数据）：先用 5x5 近似高斯核"""
    if sigma < 0.1:
        return x
    radius = 2
    coords = torch.arange(-radius, radius + 1, dtype=torch.float32, device=x.device)
    g = torch.exp(-(coords ** 2) / (2 * sigma ** 2))
    g = g / g.sum()
    k = (g[:, None] * g[None, :]).expand(3, 1, 5, 5)
    return F.conv2d(x, k, padding=radius, groups=3)


def degrade_lr(hr: torch.Tensor, scale: int) -> torch.Tensor:
    """真实感降质：模糊 → 下采样（随机方式）→ 噪声 → 轻微 JPEG 近似

    返回与 hr 同 dtype 的 LR，尺寸 /scale。全部在 GPU 上做，开销可控。
    """
    x = hr
    # 1) 随机模糊（模拟镜头/运动/低码率）—— 双三次无法逆转
    if random.random() < 0.7:
        x = gaussian_blur(x, random.uniform(0.3, 1.6))
    # 2) 随机下采样方式（不同核 → 不同失真形态）
    mode = random.choice(["bicubic", "bilinear", "area"])
    if mode == "area":
        x = F.interpolate(x, scale_factor=1.0 / scale, mode="area")
    else:
        x = F.interpolate(x, scale_factor=1.0 / scale, mode=mode,
                          align_corners=False, antialias=True)
    # 3) 噪点（模拟传感器/压缩噪声）
    if random.random() < 0.8:
        x = x + torch.randn_like(x) * random.uniform(0.002, 0.02)
    # 4) JPEG 近似：量化到较少的色阶 + 轻微块效应
    if random.random() < 0.5:
        levels = random.choice([32, 64, 128])
        x = torch.round(x * levels) / levels
    return x.clamp(0, 1)


def ssim_loss(a: torch.Tensor, b: torch.Tensor) -> torch.Tensor:
    """简化 SSIM（单窗口全局），用于抑制对比度/结构丢失"""
    mu_a, mu_b = a.mean(), b.mean()
    var_a, var_b = a.var(), b.var()
    cov = ((a - mu_a) * (b - mu_b)).mean()
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    ssim = ((2 * mu_a * mu_b + c1) * (2 * cov + c2)) / \
           ((mu_a ** 2 + mu_b ** 2 + c1) * (var_a + var_b + c2))
    return 1 - ssim


def psnr(a: torch.Tensor, b: torch.Tensor) -> float:
    mse = F.mse_loss(a.clamp(0, 1), b.clamp(0, 1)).item()
    return 99.0 if mse <= 1e-10 else 10 * torch.log10(torch.tensor(1.0 / mse)).item()


def preload(paths, crop: int, min_brightness: float):
    """预解码并过滤暗帧"""
    import numpy as np
    arrs, dropped = [], 0
    for p in paths:
        img = Image.open(p).convert("RGB")
        a = np.array(img, dtype="uint8")
        if a.mean() / 255.0 < min_brightness:
            dropped += 1
            continue
        h, w = a.shape[:2]
        if min(h, w) < crop:
            s = crop / min(h, w)
            img = img.resize((max(crop, int(w * s)), max(crop, int(h * s))), Image.BICUBIC)
            a = np.array(img, dtype="uint8")
        arrs.append(a)
    return arrs, dropped


def crop_from(arr, crop: int) -> torch.Tensor:
    import numpy as np
    h, w = arr.shape[:2]
    x, y = random.randint(0, w - crop), random.randint(0, h - crop)
    t = torch.from_numpy(np.ascontiguousarray(arr[y:y + crop, x:x + crop], dtype=np.float32) / 255.0)
    return t.permute(2, 0, 1).unsqueeze(0)


def load_patch_file(path: str, crop: int) -> torch.Tensor:
    import numpy as np
    img = Image.open(path).convert("RGB")
    w, h = img.size
    if w < crop or h < crop:
        s = crop / min(w, h)
        img = img.resize((max(crop, int(w * s)), max(crop, int(h * s))), Image.BICUBIC)
        w, h = img.size
    x, y = random.randint(0, w - crop), random.randint(0, h - crop)
    a = np.array(img.crop((x, y, x + crop, y + crop)), dtype="float32") / 255.0
    t = torch.from_numpy(a).permute(2, 0, 1).unsqueeze(0)
    return t


def evaluate(model, val_files, crop, scale, dev):
    """在验证帧上用**同一套降质**评估：模型 vs 双三次（对退化输入）"""
    model.eval()
    res = {"sr": [], "bic": []}
    with torch.no_grad():
        for p in val_files:
            hr = load_patch_file(p, crop).to(dev)
            lr = degrade_lr(hr, scale)
            with torch.amp.autocast("cuda", enabled=(dev == "cuda")):
                sr = model(lr)
            bic = F.interpolate(lr, scale_factor=scale, mode="bicubic", align_corners=False)
            res["sr"].append(psnr(sr.float(), hr))
            res["bic"].append(psnr(bic, hr))
    n = max(len(val_files), 1)
    return sum(res["sr"]) / n, sum(res["bic"]) / n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--iters", type=int, default=20000)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--crop", type=int, default=512)
    ap.add_argument("--scale", type=int, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--val-frames", type=int, default=16)
    ap.add_argument("--save-every", type=int, default=2500)
    ap.add_argument("--min-brightness", type=float, default=0.06,
                    help="过滤平均亮度低于此值的暗帧")
    ap.add_argument("--ssim-weight", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=1234)
    args = ap.parse_args()

    dev = "cuda:0" if torch.cuda.is_available() else "cpu"
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)

    frames = list_frames(args.frames)
    train_files = frames[: -args.val_frames]
    val_files = frames[-args.val_frames:]

    print(f"设备 {dev} | 帧 {len(frames)}（训练 {len(train_files)} / 验证 {len(val_files)}）")
    arrs, dropped = preload(train_files, args.crop, args.min_brightness)
    print(f"预加载 {len(arrs)} 帧（过滤暗帧 {dropped}），"
          f"{sum(a.nbytes for a in arrs)/1e9:.2f} GB")

    os.makedirs(args.out, exist_ok=True)
    model = SRVGGNetCompact(upscale=args.scale).to(dev)
    print(f"参数 {sum(p.numel() for p in model.parameters())/1e6:.2f}M")
    opt = torch.optim.Adam(model.parameters(), lr=args.lr, betas=(0.9, 0.99))
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.iters, eta_min=1e-6)
    scaler = torch.amp.GradScaler("cuda", enabled=(dev == "cuda"))

    t0, running = time.time(), 0.0
    for it in range(1, args.iters + 1):
        model.train()
        opt.zero_grad(set_to_none=True)
        lrs, hrs = [], []
        for _ in range(args.batch):
            hr = crop_from(random.choice(arrs), args.crop).to(dev, non_blocking=True)
            hrs.append(hr)
            lrs.append(degrade_lr(hr, args.scale))
        lr_b, hr_b = torch.cat(lrs), torch.cat(hrs)
        with torch.amp.autocast("cuda", enabled=(dev == "cuda")):
            out = model(lr_b)
            l1 = F.l1_loss(out, hr_b)
            loss = l1 + args.ssim_weight * ssim_loss(out.float(), hr_b)
        scaler.scale(loss).backward()
        scaler.step(opt)
        scaler.update()
        sched.step()
        running += l1.item()

        if it % 100 == 0:
            el = time.time() - t0
            print(f"iter {it:6d}/{args.iters} | L1 {running/100:.4f} | "
                  f"{it/el:.2f} it/s", flush=True)
            running = 0.0

        if it % args.save_every == 0 or it == args.iters:
            sr_ps, bic_ps = evaluate(model, val_files, args.crop, args.scale, dev)
            delta = sr_ps - bic_ps
            ckpt = {"model": model.state_dict(), "scale": args.scale,
                    "num_feat": 64, "num_conv": 16, "iter": it,
                    "psnr_sr": sr_ps, "psnr_bic": bic_ps}
            torch.save(ckpt, os.path.join(args.out, f"sr_x{args.scale}_{it}.pth"))
            torch.save(ckpt, os.path.join(args.out, "sr_latest.pth"))
            print(f"  >> 保存 {it} | 模型 {sr_ps:.2f} dB vs 双三次 {bic_ps:.2f} dB "
                  f"(Δ{delta:+.2f})", flush=True)

    print(f"完成 {((time.time()-t0)/60):.1f} 分钟")


if __name__ == "__main__":
    main()
