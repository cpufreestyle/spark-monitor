#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sr_infer.py — 用训练好的 2× 超分模型放大图片（支持切块处理大图）

用法:
  python3 sr_infer.py --model sr_out/sr_latest.pth --input frames/xxx.jpg --output out.png
  python3 sr_infer.py --model ... --input frames/ --output outdir/     # 批量
  python3 sr_infer.py --model ... --compare frames/xxx.jpg --outdir cmp/  # 与双三次对比 + 算 PSNR/SSIM

安全: 输入路径经 safe 校验（限制在 --root 指定的根目录内，默认当前目录），不调用 shell
"""
import argparse
import os

import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image

IMG_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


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


def safe_in(p: str, root: str) -> str:
    """校验输入路径：禁止 ..、必须位于 root 内；文件需后缀白名单，目录放行"""
    if ".." in p.replace("\\", "/").split("/"):
        raise SystemExit(f"拒绝：路径含 .. 段: {p}")
    root_real = os.path.realpath(root)
    rp = os.path.realpath(p)
    if not (rp == root_real or rp.startswith(root_real + os.sep)):
        raise SystemExit(f"拒绝：路径越界 {rp}（根 {root_real}）")
    if os.path.isdir(rp):
        return rp
    if not rp.lower().endswith(IMG_EXTS):
        raise SystemExit(f"拒绝：不支持的扩展名 {rp}")
    return rp


def safe_out(p: str, root: str) -> str:
    """校验输出路径：必须位于 root 内"""
    root_real = os.path.realpath(root)
    rp = os.path.realpath(p)
    if not (rp == root_real or rp.startswith(root_real + os.sep)):
        raise SystemExit(f"拒绝：输出路径越界 {rp}（根 {root_real}）")
    return rp


def load_model(path: str, dev: str):
    blob = torch.load(path, map_location=dev, weights_only=True)
    m = SRVGGNetCompact(upscale=blob.get("scale", 2),
                        num_feat=blob.get("num_feat", 64),
                        num_conv=blob.get("num_conv", 16)).to(dev)
    m.load_state_dict(blob["model"])
    m.eval()
    return m, blob.get("scale", 2)


def to_tensor(img: Image.Image) -> torch.Tensor:
    import numpy as np
    a = np.array(img.convert("RGB"), dtype="float32") / 255.0
    return torch.from_numpy(a).permute(2, 0, 1).unsqueeze(0)


def to_image(t: torch.Tensor) -> Image.Image:
    import numpy as np
    a = (t.squeeze(0).clamp(0, 1).permute(1, 2, 0).cpu().numpy() * 255.0).round().astype("uint8")
    return Image.fromarray(a)


def upscale(model, lr: torch.Tensor, scale: int, tile: int = 512, overlap: int = 16) -> torch.Tensor:
    """切块推理大图，按 overlap 融合，避免显存爆掉"""
    _, _, h, w = lr.shape
    if h <= tile and w <= tile:
        with torch.no_grad():
            return model(lr)

    out = torch.zeros(1, 3, h * scale, w * scale, device=lr.device)
    weight = torch.zeros(1, 1, h * scale, w * scale, device=lr.device)
    step = tile - overlap
    ys = list(range(0, max(h - tile, 0) + 1, step)) or [0]
    xs = list(range(0, max(w - tile, 0) + 1, step)) or [0]
    if ys[-1] + tile < h:
        ys.append(h - tile)
    if xs[-1] + tile < w:
        xs.append(w - tile)

    for y in ys:
        for x in xs:
            y = max(0, min(y, h - tile))
            x = max(0, min(x, w - tile))
            patch = lr[:, :, y:y + tile, x:x + tile]
            with torch.no_grad():
                sr = model(patch)
            out[:, :, y * scale:(y + tile) * scale, x * scale:(x + tile) * scale] += sr
            weight[:, :, y * scale:(y + tile) * scale, x * scale:(x + tile) * scale] += 1.0
    return out / weight.clamp(min=1.0)


def psnr_ssim(a: torch.Tensor, b: torch.Tensor):
    mse = F.mse_loss(a.clamp(0, 1), b.clamp(0, 1)).item()
    ps = 99.0 if mse <= 1e-10 else 10 * torch.log10(torch.tensor(1.0 / mse)).item()
    # 简化的全局 SSIM（单窗口）
    x, y = a.clamp(0, 1), b.clamp(0, 1)
    mu_x, mu_y = x.mean(), y.mean()
    var_x, var_y = x.var(), y.var()
    cov = ((x - mu_x) * (y - mu_y)).mean()
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    ssim = (((2 * mu_x * mu_y + c1) * (2 * cov + c2)) /
            ((mu_x ** 2 + mu_y ** 2 + c1) * (var_x + var_y + c2))).item()
    return ps, ssim


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--root", default=".", help="输入路径允许根目录")
    ap.add_argument("--compare", action="store_true", help="同时输出双三次结果并算 PSNR/SSIM")
    ap.add_argument("--device", default="cuda:0" if torch.cuda.is_available() else "cpu")
    ap.add_argument("--tile", type=int, default=512)
    args = ap.parse_args()

    model, scale = load_model(args.model, args.device)
    print(f"模型已加载 | scale={scale}× | 设备={args.device}")

    root_real = os.path.realpath(args.root)
    inp = safe_in(args.input, root_real)
    files = []
    if os.path.isdir(inp):
        files = [os.path.join(inp, n) for n in sorted(os.listdir(inp))
                 if n.lower().endswith(IMG_EXTS)]
    else:
        files = [inp]

    out_root = os.path.realpath(args.output)
    os.makedirs(out_root, exist_ok=True)

    for f in files:
        stem = os.path.splitext(os.path.basename(f))[0]
        hr = to_tensor(Image.open(f)).to(args.device)
        # 造 LR：把 HR 减半作为模型输入（模拟低分辨率素材）
        lr = F.interpolate(hr, scale_factor=1.0 / scale, mode="bicubic",
                           align_corners=False, antialias=True)
        sr = upscale(model, lr, scale, tile=args.tile)
        out_path = safe_out(os.path.join(out_root, f"{stem}_sr.png"), out_root)
        to_image(sr).save(out_path)
        msg = f"  {stem}: {tuple(lr.shape[-1:])} → {tuple(sr.shape[-1:])} 保存 {out_path}"
        if args.compare:
            bic = F.interpolate(lr, scale_factor=scale, mode="bicubic", align_corners=False)
            ps_sr, ss_sr = psnr_ssim(sr, hr)
            ps_bic, ss_bic = psnr_ssim(bic, hr)
            bic_path = safe_out(os.path.join(out_root, f"{stem}_bicubic.png"), out_root)
            to_image(bic).save(bic_path)
            msg += (f"\n    模型: PSNR {ps_sr:.2f} dB / SSIM {ss_sr:.4f}"
                    f"\n    双三次: PSNR {ps_bic:.2f} dB / SSIM {ss_bic:.4f}"
                    f"\n    ΔPSNR {ps_sr - ps_bic:+.2f} dB")
        print(msg, flush=True)


if __name__ == "__main__":
    main()
