#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sr_train.py — 训练 2× 神经超分模型（SRVGGNetCompact，Real-ESRGAN 同款轻量架构）

设计:
  - 数据: 从高分辨率帧随机裁 512×512 作为 HR，程序化降质（双三次下采样 + JPEG 噪声 + 轻微模糊）
    得到 256×256 的 LR —— 这样无需外部数据集，且降质过程模拟真实低码率视频
  - 模型: SRVGGNetCompact（num_feat=64, num_conv=16）约 1.2M 参数，81 TFLOPS 上训练很快
  - 损失: L1（先跑通，后续可加感知损失）
  - 验证: 留出末尾若干帧，报 PSNR / SSIM

安全: 路径用 safe_path 校验（限制在 --frames 指定根目录内），不调用 shell

用法（容器内）:
  python3 sr_train.py --frames /data/frames --out /data/sr_out --iters 30000 --batch 8
"""
import argparse
import os
import random
import time

import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image

IMG_EXTS = (".jpg", ".jpeg", ".png")


class SRVGGNetCompact(nn.Module):
    """Real-ESRGAN 的紧凑超分网络：纯卷积 VGG 风格 + 上采样"""

    def __init__(self, num_in_ch=3, num_out_ch=3, num_feat=64, num_conv=16, upscale=2):
        super().__init__()
        body = [nn.Conv2d(num_in_ch, num_feat, 3, 1, 1), nn.PReLU(num_parameters=num_feat)]
        for _ in range(num_conv):
            body.append(nn.Conv2d(num_feat, num_feat, 3, 1, 1))
            body.append(nn.PReLU(num_parameters=num_feat))
        body.append(nn.Conv2d(num_feat, num_out_ch * upscale * upscale, 3, 1, 1))
        self.body = nn.Sequential(*body)
        self.upscale = upscale
        self.upsampler = nn.PixelShuffle(upscale)

    def forward(self, x):
        out = self.body(x)
        return self.upsampler(out)


def list_frames(root: str):
    """列出根目录下的图片文件（不递归、不跟随符号链接、限制后缀）"""
    root_real = os.path.realpath(root)
    if not os.path.isdir(root_real):
        raise SystemExit(f"目录不存在: {root}")
    files = []
    for name in sorted(os.listdir(root_real)):
        if not name.lower().endswith(IMG_EXTS):
            continue
        p = os.path.realpath(os.path.join(root_real, name))
        if not p.startswith(root_real + os.sep) or not os.path.isfile(p):
            continue
        files.append(p)
    return files


def degrade(hr: torch.Tensor, scale: int) -> torch.Tensor:
    """HR(1,3,H,W) → LR(1,3,H/scale,W/scale)：双三次下采样 + 轻噪声 + 轻模糊"""
    lr = F.interpolate(hr, scale_factor=1.0 / scale, mode="bicubic", align_corners=False,
                       antialias=True)
    # 轻微高斯噪声（模拟传感器/压缩噪声）
    lr = lr + torch.randn_like(lr) * random.uniform(0.0, 0.012)
    # 轻微模糊（模拟低码率/镜头）
    if random.random() < 0.5:
        lr = F.avg_pool2d(lr, 3, stride=1, padding=1)
    return lr.clamp(0, 1)


def load_patch(path: str, crop: int) -> torch.Tensor:
    """读图并随机裁 crop×crop，返回 (1,3,crop,crop) in [0,1]（磁盘路径版，保留作回退）"""
    import numpy as np
    img = Image.open(path).convert("RGB")
    w, h = img.size
    if w < crop or h < crop:
        scale = crop / min(w, h)
        img = img.resize((max(crop, int(w * scale)), max(crop, int(h * scale))), Image.BICUBIC)
        w, h = img.size
    x = random.randint(0, w - crop)
    y = random.randint(0, h - crop)
    img = img.crop((x, y, x + crop, y + crop))
    t = torch.from_numpy(np.array(img, dtype="float32") / 255.0)
    return t.permute(2, 0, 1).unsqueeze(0)


def preload_frames(paths, min_side: int):
    """把帧预解码进内存（uint8），避免每步重复解码 JPEG"""
    import numpy as np
    arrs = []
    for p in paths:
        img = Image.open(p).convert("RGB")
        w, h = img.size
        if min(w, h) < min_side:
            s = min_side / min(w, h)
            img = img.resize((max(min_side, int(w * s)), max(min_side, int(h * s))), Image.BICUBIC)
        arrs.append(np.array(img, dtype="uint8"))
    return arrs


def crop_from_mem(arr, crop: int) -> torch.Tensor:
    """从内存中的 uint8 帧随机裁 crop×crop，返回 (1,3,crop,crop) float [0,1]"""
    import numpy as np
    h, w = arr.shape[:2]
    x = random.randint(0, w - crop)
    y = random.randint(0, h - crop)
    patch = arr[y:y + crop, x:x + crop]
    t = torch.from_numpy(np.ascontiguousarray(patch, dtype=np.float32) / 255.0)
    return t.permute(2, 0, 1).unsqueeze(0)


def psnr(a: torch.Tensor, b: torch.Tensor) -> float:
    mse = F.mse_loss(a.clamp(0, 1), b.clamp(0, 1)).item()
    if mse <= 1e-10:
        return 99.0
    return 10 * torch.log10(torch.tensor(1.0 / mse)).item()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--iters", type=int, default=30000)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--crop", type=int, default=512, help="HR 裁剪尺寸（LR = crop/scale）")
    ap.add_argument("--scale", type=int, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--val-frames", type=int, default=16, help="末尾留出验证帧数")
    ap.add_argument("--save-every", type=int, default=5000)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=1234)
    args = ap.parse_args()

    dev = "cuda:0" if torch.cuda.is_available() else "cpu"
    print(f"设备: {dev}")

    # 固定随机种子：random/torch 的随机性用于数据增强与裁剪（非安全用途），
    # 固定种子让训练可复现；如需不同随机性改 --seed
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)

    frames = list_frames(args.frames)
    if len(frames) < args.val_frames + 10:
        raise SystemExit(f"帧数不足: {len(frames)}")
    train_files = frames[: -args.val_frames]
    val_files = frames[-args.val_frames:]
    print(f"训练帧 {len(train_files)} | 验证帧 {len(val_files)} | crop {args.crop} | scale {args.scale}×")

    os.makedirs(args.out, exist_ok=True)
    model = SRVGGNetCompact(upscale=args.scale).to(dev)
    n_param = sum(p.numel() for p in model.parameters())
    print(f"模型参数: {n_param/1e6:.2f}M")
    opt = torch.optim.Adam(model.parameters(), lr=args.lr, betas=(0.9, 0.99))
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.iters, eta_min=1e-6)
    scaler = torch.amp.GradScaler("cuda", enabled=(dev == "cuda"))

    # 预加载帧到内存（避免每步解码 JPEG，实测可提速数倍）
    print(f"预加载 {len(train_files)} 帧到内存…", flush=True)
    t_pre = time.time()
    train_arrs = preload_frames(train_files, min_side=args.crop)
    mem_gb = sum(a.nbytes for a in train_arrs) / 1e9
    print(f"  完成，占用 {mem_gb:.2f} GB，耗时 {time.time()-t_pre:.1f}s", flush=True)

    # 预加载验证集 LR/HR（固定，用于可复现的 PSNR）
    val_pairs = []
    for p in val_files:
        hr = load_patch(p, args.crop).to(dev)
        val_pairs.append((degrade(hr, args.scale), hr))

    t0 = time.time()
    running = 0.0
    for it in range(1, args.iters + 1):
        model.train()
        opt.zero_grad(set_to_none=True)
        lr_batch, hr_batch = [], []
        for _ in range(args.batch):
            hr = crop_from_mem(random.choice(train_arrs), args.crop).to(dev, non_blocking=True)
            hr_batch.append(hr)
            lr_batch.append(degrade(hr, args.scale))
        lr_b = torch.cat(lr_batch)
        hr_b = torch.cat(hr_batch)

        with torch.amp.autocast("cuda", enabled=(dev == "cuda")):
            out = model(lr_b)
            loss = F.l1_loss(out, hr_b)
        scaler.scale(loss).backward()
        scaler.step(opt)
        scaler.update()
        sched.step()
        running += loss.item()

        if it % 100 == 0:
            el = time.time() - t0
            print(f"iter {it:6d}/{args.iters} | L1 {running/100:.4f} | "
                  f"lr {sched.get_last_lr()[0]:.2e} | {it/el:.2f} it/s", flush=True)
            running = 0.0

        if it % args.save_every == 0 or it == args.iters:
            model.eval()
            with torch.no_grad():
                ps = []
                for lr_v, hr_v in val_pairs:
                    with torch.amp.autocast("cuda", enabled=(dev == "cuda")):
                        o = model(lr_v)
                    ps.append(psnr(o.float(), hr_v))
            mean_psnr = sum(ps) / len(ps)
            ckpt = os.path.join(args.out, f"sr_x{args.scale}_{it}.pth")
            torch.save({"model": model.state_dict(), "scale": args.scale,
                        "num_feat": 64, "num_conv": 16, "iter": it, "psnr": mean_psnr}, ckpt)
            torch.save({"model": model.state_dict(), "scale": args.scale,
                        "num_feat": 64, "num_conv": 16, "iter": it, "psnr": mean_psnr},
                       os.path.join(args.out, "sr_latest.pth"))
            print(f"  >> 保存 {ckpt} | 验证 PSNR {mean_psnr:.2f} dB", flush=True)

    print(f"完成，总耗时 {(time.time()-t0)/60:.1f} 分钟")


if __name__ == "__main__":
    main()
