#!/usr/bin/env python3
"""Edit + overlays + audio for a 60-second Reels video.

  python3 build.py                 -> out/{slug}-v1.mp4 (needs all shots rendered)
  python3 build.py 1 5 17 45 57    -> preview stills at those seconds in out/preview/

Backgrounds come from the Blender PNG sequences in work/shots/NN/ (see
tools/shot_render.py). Overlays (flip-clock timer, word-by-word captions,
number cards, AI label) are drawn here in Pillow so text stays sharp.
"""
import math
import os
import subprocess
import sys
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))
from topic import FPS, IMAGES, SCRIPT, SEGMENTS, SLUG, WHIPS  # noqa: E402

W, H = 1080, 1920
DUR = 60.0
NFRAMES = int(DUR * FPS)
YELLOW = (255, 212, 59)
WHITE = (255, 255, 255)
GREY = (200, 200, 195)
FD = "/usr/share/fonts/opentype/inter/"
F_XB = FD + "Inter-ExtraBold.otf"
F_B = FD + "Inter-Bold.otf"
F_M = FD + "Inter-Medium.otf"
SAFE_RIGHT = 56
SAFE_BOTTOM = int(H * 0.85)

_fonts = {}


def font(path, size):
    k = (path, size)
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(path, size)
    return _fonts[k]


def ease_out(p):
    p = min(max(p, 0.0), 1.0)
    return 1 - (1 - p) ** 3


def ease_in_out(p):
    p = min(max(p, 0.0), 1.0)
    return p * p * (3 - 2 * p)


def seg_at(t):
    for i, (a, b, _img) in enumerate(SEGMENTS):
        if a <= t < b:
            return i
    return len(SEGMENTS) - 1


# ------------------------------------------------------------------ timer
class FlipTimer:
    S = 0.62
    POS = (44, 150)
    TW, TH, PAD, R_FRAME, R_TILE = 176, 170, 14, 36, 26
    FLIP = 0.35

    def __init__(self):
        self.fw = self.PAD * 3 + self.TW * 2
        self.fh = self.PAD * 2 + self.TH
        fr = Image.new("RGBA", (self.fw, self.fh), (0, 0, 0, 0))
        ImageDraw.Draw(fr).rounded_rectangle([0, 0, self.fw - 1, self.fh - 1], self.R_FRAME,
                                             fill=(45, 45, 45, 235))
        self.frame = fr
        self.cache = {}

    def tile(self, txt, color):
        k = (txt, color)
        if k not in self.cache:
            im = Image.new("RGBA", (self.TW, self.TH), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.rounded_rectangle([0, 0, self.TW - 1, self.TH - 1], self.R_TILE, fill=(22, 22, 22, 255))
            d.text((self.TW / 2, self.TH / 2), txt, font=font(F_XB, 108), fill=color, anchor="mm")
            self.cache[k] = im
        return self.cache[k]

    def split_line(self, im):
        d = ImageDraw.Draw(im)
        d.rectangle([0, self.TH // 2 - 3, self.TW, self.TH // 2 + 2], fill=(0, 0, 0, 255))
        return im

    def flip_tile(self, old, new, p):
        """p in [0,1] over FLIP seconds. Underneath: new top + old bottom.
        first half: old top shrinks down to the centre line;
        second half: new bottom grows down from the centre line."""
        h2 = self.TH // 2
        im = Image.new("RGBA", (self.TW, self.TH), (0, 0, 0, 0))
        im.paste(new.crop((0, 0, self.TW, h2)), (0, 0))
        im.paste(old.crop((0, h2, self.TW, self.TH)), (0, h2))
        if p < 0.5:
            k = 1 - p / 0.5
            hh = max(1, int(round(h2 * k)))
            top = old.crop((0, 0, self.TW, h2)).resize((self.TW, hh), Image.BILINEAR)
            # darken as it folds
            top = Image.blend(top, Image.new("RGBA", top.size, (0, 0, 0, 255)), 0.35 * (1 - k))
            im.alpha_composite(top, (0, h2 - hh))
        else:
            k = (p - 0.5) / 0.5
            hh = max(1, int(round(h2 * k)))
            bot = new.crop((0, h2, self.TW, self.TH)).resize((self.TW, hh), Image.BILINEAR)
            bot = Image.blend(bot, Image.new("RGBA", bot.size, (0, 0, 0, 255)), 0.35 * (1 - k))
            im.alpha_composite(bot, (0, h2))
        return im

    def render(self, t):
        val = max(0, min(60, math.ceil(DUR - t - 1e-9)))
        color = YELLOW if t >= 50 else (176, 176, 176)
        mm, ss = divmod(val, 60)
        im = self.frame.copy()
        since = t - math.floor(t + 1e-9)          # flips happen on whole seconds
        flipping = t >= 1 and since < self.FLIP
        prev = val + 1
        pm, ps = divmod(prev, 60)
        pcol = YELLOW if (t - since - 1e-6) >= 50 else (176, 176, 176)
        for i, (cur, old) in enumerate(((mm, pm), (ss, ps))):
            x = self.PAD + i * (self.TW + self.PAD)
            new_t = self.tile("%02d" % cur, color)
            if flipping and cur != old:
                tl = self.flip_tile(self.tile("%02d" % old, pcol), new_t, since / self.FLIP)
            else:
                tl = new_t.copy()
            im.alpha_composite(self.split_line(tl), (x, self.PAD))
        return im.resize((round(self.fw * self.S), round(self.fh * self.S)), Image.LANCZOS)


# ------------------------------------------------------------------ captions
CAP_Y, CAP_X, CAP_LH, CAP_GAP, CAP_SIZE = 430, 60, 84, 40, 66


def layout_caption(lines):
    """-> list of (word, highlight, x, y_line), last_line_bottom_y.
    Lines wider than the safe width are wrapped at a word boundary."""
    f = font(F_XB, CAP_SIZE)
    maxw = W - CAP_X - SAFE_RIGHT + 6   # 6 px tolerance into the 56 px reserve
    words_out, y = [], CAP_Y
    hl = False
    wrapped = []
    for line in lines:
        if line == "":
            wrapped.append(None)
            continue
        toks = line.split(" ")
        cur = []
        for tk in toks:
            test = " ".join(x.replace("*", "") for x in cur + [tk])
            if cur and f.getlength(test) > maxw:
                wrapped.append(cur)
                cur = [tk]
            else:
                cur.append(tk)
        wrapped.append(cur)
    last_bottom = CAP_Y
    for toks in wrapped:
        if toks is None:
            y += CAP_GAP
            continue
        x = CAP_X
        for tk in toks:
            start_hl = tk.startswith("*") or tk.startswith("...*")
            word = tk.replace("*", "")
            if start_hl:
                hl = True
            words_out.append((word, hl, x, y))
            if tk.rstrip(".,:;!?").endswith("*") or tk.endswith("*"):
                hl = False
            x += f.getlength(word + " ")
        last_bottom = y + CAP_LH
        y += CAP_LH
    return words_out, last_bottom, wrapped


class Caption:
    def __init__(self, lines):
        self.words, self.bottom, self.wrapped = layout_caption(lines)
        f = font(F_XB, CAP_SIZE)
        self.sprites = []
        for word, hl, x, y in self.words:
            bb = f.getbbox(word)
            pad = 14
            w, h = bb[2] + pad * 2 + 4, bb[3] + pad * 2 + 6
            sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(sh).text((pad + 3, pad + 4), word, font=f, fill=(0, 0, 0, 200))
            sh = sh.filter(ImageFilter.GaussianBlur(2))   # ~4 px soft shadow, offset (3,4)
            ImageDraw.Draw(sh).text((pad, pad), word, font=f, fill=YELLOW if hl else WHITE)
            self.sprites.append((sh, int(x) - pad, int(y) - pad))

    def draw(self, canvas, lt):
        for k, (spr, x, y) in enumerate(self.sprites):
            t0 = 0.15 + k * 0.17
            if lt < t0:
                break
            e = ease_out((lt - t0) / 0.22)
            s = spr
            if e < 1:
                a = np.asarray(spr).copy()
                a[..., 3] = (a[..., 3] * e).astype(np.uint8)
                s = Image.fromarray(a)
            canvas.alpha_composite(s, (x, y + int(round(24 * (1 - e)))))


# ------------------------------------------------------------------ cards
class Card:
    def __init__(self, number, label, source, top):
        x0, x1 = 50, W - 50
        pad = 44
        fn, fl, fs = font(F_XB, 150), font(F_B, 44), font(F_M, 30)
        labels = label.split("\n")
        nb = fn.getbbox(number)
        hn = nb[3] - nb[1]
        lh = 56
        h = pad + hn + 30 + lh * len(labels) + 18 + 38 + pad - 6
        im = Image.new("RGBA", (x1 - x0, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, x1 - x0 - 1, h - 1], 34, fill=(10, 10, 10, 205), outline=YELLOW,
                            width=4)
        y = pad
        d.text((pad, y - nb[1]), number, font=fn, fill=YELLOW)
        y += hn + 30
        for ln in labels:
            d.text((pad, y), ln, font=fl, fill=WHITE)
            y += lh
        y += 18
        d.text((pad, y), source, font=fs, fill=GREY)
        self.im, self.x, self.y = im, x0, top
        self.overflow = [s for s in [number] + labels + [source]
                         if max(fn.getlength(number), *[fl.getlength(l) for l in labels],
                                fs.getlength(source)) > (x1 - x0 - 2 * pad)]
        self.bottom = top + h

    def draw(self, canvas, lt):
        p = (lt - 1.0) / 0.5
        if p <= 0:
            return
        e = ease_out(p)
        s = 0.85 + 0.15 * e
        im = self.im
        if s < 0.999:
            im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.BILINEAR)
        if e < 1:
            a = np.asarray(im).copy()
            a[..., 3] = (a[..., 3] * e).astype(np.uint8)
            im = Image.fromarray(a)
        cx, cy = self.x + self.im.width / 2, self.y + self.im.height / 2
        canvas.alpha_composite(im, (int(cx - im.width / 2), int(cy - im.height / 2)))


# ------------------------------------------------------------------ backgrounds
def bg_frame(seg, local):
    """local frame index (0-based, may run past the segment end into handles)."""
    d = os.path.join("work", "shots", "%02d" % (seg + 1))
    p = os.path.join(d, "f_%04d.png" % (local + 1))
    if os.path.exists(p):
        return Image.open(p).convert("RGB")
    # fallback for previews before a shot is rendered: static source image
    img = SEGMENTS[seg][2]
    src = IMAGES.get(img) or IMAGES[1]
    im = Image.open(os.path.join("images", src)).convert("RGB").resize((W, H), Image.LANCZOS)
    MISSING.add(seg + 1)
    return im


MISSING = set()


def whip(a, b, p):
    """p in [0,1]: a slides out left, b slides in from the right, heavy
    horizontal motion blur peaking at the cut."""
    e = ease_in_out(p)
    off = int(W * 0.35 * e) if p < 0.5 else -int(W * 0.35 * (1 - e))
    src = a if p < 0.5 else b
    blur = 1 - abs(p - 0.5) * 2              # 0 at the ends, 1 at the cut
    arr = np.asarray(src).astype(np.float32)
    arr = np.roll(arr, -off, axis=1)
    n = int(6 + 120 * blur)
    if n > 1:
        k = np.ones(n, np.float32) / n
        cs = np.cumsum(np.pad(arr, ((0, 0), (n, n), (0, 0)), mode="edge"), axis=1)
        arr = (cs[:, n:-n] - cs[:, :-2 * n]) / n
        arr = arr[:, :W] if arr.shape[1] >= W else np.pad(arr, ((0, 0), (0, W - arr.shape[1]), (0, 0)),
                                                          mode="edge")
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def background(n):
    t = n / FPS
    si = seg_at(t)
    a, b, _ = SEGMENTS[si]
    local = n - int(round(a * FPS))
    for after, length in WHIPS.items():
        cut = int(round(SEGMENTS[after - 1][1] * FPS))
        half = length // 2
        if cut - half <= n < cut + half:
            p = (n - (cut - half) + 0.5) / length
            ia = after - 1
            la = n - int(round(SEGMENTS[ia][0] * FPS))
            lb = n - cut
            fa = bg_frame(ia, la)
            fb = bg_frame(ia + 1, max(lb, 0))
            return whip(fa, fb, p)
    return bg_frame(si, local)


# ------------------------------------------------------------------ legibility scrim
def make_scrim(top, bottom, peak=0.42):
    """soft dark band behind the caption/card block (feathered, no hard box)."""
    y = np.arange(H, dtype=np.float32)
    fin, fout = 140.0, 200.0
    a = np.clip((y - (top - fin)) / fin, 0, 1) * np.clip(((bottom + fout) - y) / fout, 0, 1)
    a = a * a * (3 - 2 * a) * peak
    x = np.arange(W, dtype=np.float32)
    hx = 1 - 0.35 * np.clip((x - 0.55 * W) / (0.45 * W), 0, 1)   # a little lighter to the right
    alpha = (a[:, None] * hx[None, :] * 255).astype(np.uint8)
    im = np.zeros((H, W, 4), np.uint8)
    im[..., 3] = alpha
    return Image.fromarray(im, "RGBA")


# ------------------------------------------------------------------ frame
class Overlays:
    def __init__(self):
        self.timer = FlipTimer()
        self.caps, self.cards = {}, {}
        for i in range(len(SEGMENTS)):
            sc = SCRIPT[i + 1]
            c = Caption(sc["lines"])
            self.caps[i] = c
            if "card" in sc:
                self.cards[i] = Card(*sc["card"], top=c.bottom + 30)
        self.scrims = {i: make_scrim(CAP_Y - 20, (self.cards[i].bottom if i in self.cards
                                                   else self.caps[i].bottom))
                       for i in range(len(SEGMENTS))}
        ai = Image.new("RGBA", (260, 40), (0, 0, 0, 0))
        ImageDraw.Draw(ai).text((0, 0), "AI bilan yaratilgan", font=font(F_M, 24),
                                fill=(205, 205, 200, 230))
        self.ai = ai

    def report(self):
        msgs = []
        for i, c in self.caps.items():
            if len(c.wrapped) != len(SCRIPT[i + 1]["lines"]):
                msgs.append("segment %d: a caption line was wider than the safe area and wrapped" % (i + 1))
        for i, cd in self.cards.items():
            if cd.bottom > SAFE_BOTTOM:
                msgs.append("segment %d: card bottom %d enters bottom 15%%" % (i + 1, cd.bottom))
            if cd.overflow:
                msgs.append("segment %d: card text overflow" % (i + 1))
        for i, c in self.caps.items():
            if c.bottom > SAFE_BOTTOM:
                msgs.append("segment %d: caption enters bottom 15%%" % (i + 1))
        return msgs

    def frame(self, n):
        t = n / FPS
        si = seg_at(t)
        lt = t - SEGMENTS[si][0]
        canvas = background(n).convert("RGBA")
        canvas.alpha_composite(self.scrims[si])
        self.caps[si].draw(canvas, lt)
        if si in self.cards:
            self.cards[si].draw(canvas, lt)
        canvas.alpha_composite(self.timer.render(t), FlipTimer.POS)
        canvas.alpha_composite(self.ai, (W - 260, H - 330))
        return canvas.convert("RGB")


# ------------------------------------------------------------------ audio
SR = 44100


def make_audio(path):
    n = int(DUR * SR)
    rng = np.random.default_rng(7)
    out = np.zeros(n, np.float64)
    # wind bed: one-pole low-passed white noise with a slow swell
    wn = rng.standard_normal(n)
    a = math.exp(-2 * math.pi * 350 / SR)
    lp = np.empty(n)
    acc = 0.0
    for i in range(0, n, 4096):           # vectorised in chunks via lfilter-like recurrence
        seg = wn[i:i + 4096]
        buf = np.empty_like(seg)
        for j, x in enumerate(seg):
            acc = a * acc + (1 - a) * x
            buf[j] = acc
        lp[i:i + 4096] = buf
    tt = np.arange(n) / SR
    swell = 0.75 + 0.25 * np.sin(2 * np.pi * tt / 9.0) * np.sin(2 * np.pi * tt / 3.7 + 1)
    out += lp / (np.abs(lp).max() + 1e-9) * 0.05 * swell

    def add(sig, t0):
        i0 = int(t0 * SR)
        i1 = min(n, i0 + len(sig))
        if i0 < n:
            out[i0:i1] += sig[:i1 - i0]

    # flip clack ~0.17 s after every whole second (flap lands)
    L = int(0.09 * SR)
    tc = np.arange(L) / SR
    for k in range(1, 60):
        f = 2200 if k >= 50 else 1500
        burst = rng.standard_normal(L) * np.exp(-tc / 0.006) * 0.18
        tone = np.sin(2 * np.pi * f * tc) * np.exp(-tc / 0.018) * 0.16
        add(burst + tone, k + 0.17)
    # low hit on each number card (appears 1.0 s into its segment)
    L = int(0.9 * SR)
    th = np.arange(L) / SR
    for i in SCRIPT_CARDS():
        fr = 38 + 40 * np.exp(-th / 0.06)
        ph = 2 * np.pi * np.cumsum(fr) / SR
        hit = np.sin(ph) * np.exp(-th / 0.28) * 0.55
        hit += rng.standard_normal(L) * np.exp(-th / 0.01) * 0.08
        add(hit, SEGMENTS[i][0] + 1.0)
    # whoosh on whip transitions: band-limited noise swell centred on the cut
    for after, length in WHIPS.items():
        cut = SEGMENTS[after - 1][1]
        Lw = int(0.55 * SR)
        tw = np.arange(Lw) / SR
        nz = rng.standard_normal(Lw)
        # sweep a one-pole low-pass cutoff up then down
        env = np.sin(np.pi * tw / tw[-1]) ** 2
        fc = 300 + 3500 * env
        y = np.empty(Lw)
        acc = 0.0
        for j in range(Lw):
            aa = math.exp(-2 * math.pi * fc[j] / SR)
            acc = aa * acc + (1 - aa) * nz[j]
            y[j] = acc
        add(y / (np.abs(y).max() + 1e-9) * env * 0.35, cut - 0.30)
    out = np.clip(out, -1, 1)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((out * 32767).astype("<i2").tobytes())


def SCRIPT_CARDS():
    return [i for i in range(len(SEGMENTS)) if "card" in SCRIPT[i + 1]]


# ------------------------------------------------------------------ main
def main(argv):
    ov = Overlays()
    for m in ov.report():
        print("CHECK:", m)
    if argv:
        os.makedirs("out/preview", exist_ok=True)
        for a in argv:
            t = float(a)
            n = min(NFRAMES - 1, int(round(t * FPS)))
            p = "out/preview/t%05.2f.png" % t
            ov.frame(n).save(p)
            print("saved", p)
        if MISSING:
            print("NOTE: no 3D render yet for shots", sorted(MISSING), "- static source image used")
        return
    os.makedirs("out", exist_ok=True)
    wav = "work/audio.wav"
    os.makedirs("work", exist_ok=True)
    make_audio(wav)
    dst = "out/%s-v1.mp4" % SLUG
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", "%dx%d" % (W, H), "-r", str(FPS), "-i", "-", "-i", wav,
           "-c:v", "libx264", "-preset", "slow", "-crf", "20", "-pix_fmt", "yuv420p",
           "-profile:v", "high", "-movflags", "+faststart",
           "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "1",
           "-t", "%.3f" % DUR, dst]
    pr = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for n in range(NFRAMES):
        pr.stdin.write(ov.frame(n).tobytes())
        if n % 150 == 0:
            print("frame", n, flush=True)
    pr.stdin.close()
    pr.wait()
    if MISSING:
        print("WARNING: static fallback used for shots", sorted(MISSING))
    print("wrote", dst)


if __name__ == "__main__":
    main(sys.argv[1:])
