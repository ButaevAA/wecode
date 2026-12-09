#!/usr/bin/env python3
"""Upscale source images, estimate depth with Depth Anything V2 Large, and
write edge-softened 16-bit depth maps plus padded (overscan) textures.

Usage: python3 tools/depth.py images/A.png [images/B.png ...]
Outputs (work/<stem>/):
  color.png      upscaled colour, 1440x2560
  depth16.png    16-bit disparity (65535 = nearest), smoothed, 1440x2560
  depth_raw16.png  unsmoothed model output (for inspection)
  depth_preview.png  8-bit preview
Runs fully offline after the first model download (weights cached by HF).
"""
import os
import sys

import cv2
import numpy as np
import torch
from PIL import Image
from transformers import AutoImageProcessor, AutoModelForDepthEstimation

MODEL = "depth-anything/Depth-Anything-V2-Large-hf"
W, H = 1440, 2560


def smooth_depth(d):
    """d: float32 disparity in [0,1], near = 1.
    1) bilateral filter removes model noise while keeping edges,
    2) grey dilation pushes foreground edges ~6 px outward so stretching
       happens on background pixels, not on the subject's silhouette,
    3) a small gaussian turns hard steps into ramps (no rubber-sheet tears)."""
    d = cv2.bilateralFilter(d, d=9, sigmaColor=0.08, sigmaSpace=7)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13))
    d = cv2.dilate(d, k)
    d = cv2.GaussianBlur(d, (0, 0), sigmaX=5)
    return np.clip(d, 0, 1)


PAD = 0.15  # overscan on every side, fraction of the image size


def _pad(a, px, py):
    """mirror-extend, increasingly blurred toward the outer edge."""
    h, w = a.shape[:2]
    e = cv2.copyMakeBorder(a, py, py, px, px, cv2.BORDER_REFLECT_101).astype(np.float32)
    yy, xx = np.mgrid[0:h + 2 * py, 0:w + 2 * px].astype(np.float32)
    dx = np.maximum(np.maximum(px - xx, xx - (w + px - 1)), 0) / px
    dy = np.maximum(np.maximum(py - yy, yy - (h + py - 1)), 0) / py
    t = np.clip(np.maximum(dx, dy), 0, 1)
    if e.ndim == 3:
        t = t[..., None]
    return e * (1 - t) + cv2.GaussianBlur(e, (0, 0), 18) * t


def pad_outputs(out, fg_thr=None):
    """Write padded (overscan) textures/depths. With layers, also split the
    image into a foreground cut-out (depth > threshold) and a background
    whose hidden part is inpainted, so parallax never stretches edges."""
    col = cv2.imread(os.path.join(out, "color.png"))
    dep = cv2.imread(os.path.join(out, "depth16.png"), -1).astype(np.float32) / 65535
    raw = cv2.imread(os.path.join(out, "depth_raw16.png"), -1).astype(np.float32) / 65535
    h, w = dep.shape
    px, py = int(round(w * PAD)), int(round(h * PAD))
    u8 = lambda a: np.clip(a, 0, 255).astype(np.uint8)
    u16 = lambda a: (np.clip(a, 0, 1) * 65535).astype(np.uint16)
    cv2.imwrite(os.path.join(out, "color_pad.png"), u8(_pad(col, px, py)))
    cv2.imwrite(os.path.join(out, "depth_pad16.png"), u16(_pad(dep, px, py)))

    # ---- layer split ----
    rawb = cv2.bilateralFilter(raw, d=7, sigmaColor=0.05, sigmaSpace=5)
    if fg_thr is None:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from topic import FG_THR
        fg_thr = FG_THR.get(os.path.basename(out.rstrip("/")))
    if fg_thr is None:
        fg_thr, _ = cv2.threshold((rawb * 255).astype(np.uint8), 0, 255,
                                  cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        fg_thr /= 255.0
    m = (rawb > fg_thr).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    # drop tiny islands
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    keep = np.zeros(n, bool)
    keep[1:] = st[1:, cv2.CC_STAT_AREA] > 400
    m = keep[lab].astype(np.uint8)
    alpha = cv2.GaussianBlur(cv2.dilate(m, np.ones((3, 3), np.uint8)).astype(np.float32), (0, 0), 1.2)
    # background: inpaint a slightly larger region so foreground halos don't leak
    hole = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17, 17)))
    sm = 2  # inpaint at half res for speed, then composite
    colS = cv2.resize(col, (w // sm, h // sm), interpolation=cv2.INTER_AREA)
    holeS = cv2.resize(hole, (w // sm, h // sm), interpolation=cv2.INTER_NEAREST)
    bgS = cv2.inpaint(colS, holeS, 9, cv2.INPAINT_TELEA)
    bg = cv2.resize(bgS, (w, h), interpolation=cv2.INTER_CUBIC)
    bg = cv2.GaussianBlur(bg, (0, 0), 2.0)
    hf = cv2.GaussianBlur(hole.astype(np.float32), (0, 0), 2)[..., None]
    bgcol = col * (1 - hf) + bg * hf
    depS = cv2.resize(dep, (w // sm, h // sm), interpolation=cv2.INTER_AREA)
    # background depth: remove the foreground, fill from surrounding background
    bgdS = cv2.inpaint((cv2.resize(raw, (w // sm, h // sm)) * 65535).astype(np.uint16),
                       holeS, 15, cv2.INPAINT_TELEA).astype(np.float32) / 65535
    bgd = cv2.resize(bgdS, (w, h), interpolation=cv2.INTER_CUBIC)
    bgd = cv2.GaussianBlur(cv2.bilateralFilter(bgd, 9, 0.08, 7), (0, 0), 4)
    bgd = np.minimum(bgd, fg_thr)          # background never pokes in front of the cut
    # foreground depth: sharp-ish inside the mask, extended outward beyond it
    fgd = np.maximum(cv2.bilateralFilter(raw, 9, 0.08, 7), fg_thr)  # never behind the cut
    ext = cv2.dilate(fgd * m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (41, 41)))
    fgd = np.maximum(np.where(m > 0, fgd, ext), fg_thr)  # transparent part floats in front too
    fgd = cv2.GaussianBlur(fgd, (0, 0), 1.5)
    fg = np.dstack([col, alpha * 255])
    cv2.imwrite(os.path.join(out, "fg_pad.png"), u8(_pad(fg, px, py)))
    cv2.imwrite(os.path.join(out, "fgdepth_pad16.png"), u16(_pad(fgd, px, py)))
    cv2.imwrite(os.path.join(out, "bg_pad.png"), u8(_pad(bgcol, px, py)))
    cv2.imwrite(os.path.join(out, "bgdepth_pad16.png"), u16(_pad(bgd, px, py)))
    cv2.imwrite(os.path.join(out, "layers_preview.jpg"),
                np.hstack([u8(col * alpha[..., None]), u8(bgcol)])[::4, ::4])
    print("  layers: threshold %.3f, fg %.1f%%" % (fg_thr, 100 * m.mean()))


def main(paths):
    if paths and paths[0] == "--pad-only":
        thr = None
        files = []
        for p in paths[1:]:
            if p.startswith("--thr="):
                thr = float(p[6:])
            else:
                files.append(p)
        for p in files:
            pad_outputs(os.path.join("work", os.path.splitext(os.path.basename(p))[0]), thr)
        return
    torch.set_num_threads(os.cpu_count() or 4)
    proc = AutoImageProcessor.from_pretrained(MODEL)
    model = AutoModelForDepthEstimation.from_pretrained(MODEL).eval()
    for p in paths:
        stem = os.path.splitext(os.path.basename(p))[0]
        out = os.path.join("work", stem)
        os.makedirs(out, exist_ok=True)
        img = Image.open(p).convert("RGB").resize((W, H), Image.LANCZOS)
        img.save(os.path.join(out, "color.png"))
        # model runs on a 518-px short side internally; feed a moderate size
        inp = proc(images=img.resize((W // 2, H // 2), Image.LANCZOS), return_tensors="pt")
        with torch.no_grad():
            pred = model(**inp).predicted_depth  # relative disparity, larger = nearer
        pred = torch.nn.functional.interpolate(pred[:, None], size=(H, W), mode="bicubic",
                                               align_corners=False)[0, 0].numpy()
        lo, hi = np.percentile(pred, 0.5), np.percentile(pred, 99.5)
        d = np.clip((pred - lo) / (hi - lo + 1e-8), 0, 1).astype(np.float32)
        cv2.imwrite(os.path.join(out, "depth_raw16.png"), (d * 65535).astype(np.uint16))
        ds = smooth_depth(d)
        cv2.imwrite(os.path.join(out, "depth16.png"), (ds * 65535).astype(np.uint16))
        prev = cv2.applyColorMap((ds * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
        cv2.imwrite(os.path.join(out, "depth_preview.png"), prev)
        pad_outputs(out)
        print(stem, "ok", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
