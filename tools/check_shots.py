#!/usr/bin/env python3
"""Quick low-res check of every shot's camera move (first / middle / last frame)
before committing to the full render. Writes out/check_shots.jpg.

  python3 tools/check_shots.py [shot ...]
"""
import os
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from topic import FPS, SEGMENTS, SHOTS  # noqa: E402

shots = [int(a) for a in sys.argv[1:]] or sorted(SHOTS)
rows = []
for s in shots:
    a, b, _ = SEGMENTS[s - 1]
    n = int(round((b - a) * FPS))
    frames = [1, (n + 1) // 2, n]
    out = "work/check/%02d" % s
    r = subprocess.run(["blender", "-b", "-P", "tools/shot_render.py", "--", str(s), "--frames",
                        ",".join(map(str, frames)), "--samples", "6", "--scale", "0.3", "--out", out],
                       capture_output=True, text=True, check=True)
    print([ln for ln in r.stdout.splitlines() if ln.startswith("ZOOM")])
    rows.append((s, [Image.open("%s/f_%04d.png" % (out, f)).convert("RGB") for f in frames]))
    print("shot", s, "ok", flush=True)

tw, th = rows[0][1][0].size
f = ImageFont.truetype("/usr/share/fonts/opentype/inter/Inter-Bold.otf", 22)
per = 3
cols = 2  # two shots side by side
sheet = Image.new("RGB", (cols * (per * tw + 20), ((len(rows) + 1) // 2) * (th + 10)), (15, 15, 15))
d = ImageDraw.Draw(sheet)
for i, (s, ims) in enumerate(rows):
    x0 = (i % cols) * (per * tw + 20)
    y0 = (i // cols) * (th + 10)
    for j, im in enumerate(ims):
        sheet.paste(im, (x0 + j * tw, y0))
    d.text((x0 + 6, y0 + 4), "shot %d" % s, font=f, fill=(255, 212, 59))
sheet.save("out/check_shots.jpg", quality=88)
print("out/check_shots.jpg", sheet.size)
