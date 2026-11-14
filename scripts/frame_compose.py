# -*- coding: utf-8 -*-
"""通用帧合成：单/双路 PNG 帧 + 顶部数据表 → GIF / MP4。

运行于 **face 环境**（Pillow / numpy / imageio_ffmpeg）。

配置字段（完整例子见 assets/config_cable.json）：
{
  "out_dir": "...", "nframes": 125,
  "left":  {"frames_dir":"...", "pattern":"f_%03d.png", "crop":null},
  "right": {"frames_dir":"...", "pattern":"f%03d.png", "crop":"auto"},
  "content_height": 870, "gap": 36,
  "table": {
    "enabled": true, "size": 41, "band": null,
    "font":"C:/Windows/Fonts/times.ttf", "font_italic":"C:/Windows/Fonts/timesi.ttf",
    "columns":["L1","L2","L3","L4"],
    "colors":["#C1440E","#B0486E","#1F7F81","#3D7D33"],
    "rows":[{"label":"A_{f} [m^{2}]","source":"A","fmt":"%.3f"},
            {"label":"H [m]","source":"H","fmt":"%.2f"}],
    "time":{"enabled":true,"label":"T [min]","fmt":"%03d"}
  },
  "series_file": "series.json",
  "duration_ms": 130, "hold_frames": 10,
  "gif_width": 900, "gif_colors": 160,
  "make_mp4": true, "make_gif": true,
  "mp4_name": "animation.mp4", "gif_name": "animation.gif",
  "keep_frames": false, "probe_frames": [0,31,79,124]
}

label 支持 `_{...}` 下标与 `^{...}` 上标（Times 斜体下标 / Times 上标）。
series_file 结构： {"columns":[...], "series":{"A":[[...],...], "H":[[...],...]}}
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ap = argparse.ArgumentParser()
ap.add_argument("--config", required=True)
ap.add_argument("--test", action="store_true", help="只出 probe_frames 的预览图，不编码")
a = ap.parse_args()
cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
OUT = Path(os.path.abspath(cfg["out_dir"]))
OUT.mkdir(parents=True, exist_ok=True)
N = int(cfg["nframes"])
MS = float(cfg.get("duration_ms", 130))
HOLD = int(cfg.get("hold_frames", 10))

SER = {}
if cfg.get("series_file"):
    SER = json.loads(Path(cfg["series_file"]).read_text(encoding="utf-8"))["series"]

T = cfg.get("table") or {}
DARK, GREY = (26, 26, 26), (92, 92, 92)
FT = T.get("font", r"C:\Windows\Fonts\times.ttf")
FT_IT = T.get("font_italic", r"C:\Windows\Fonts\timesi.ttf")


def font(sz, italic=False):
    return ImageFont.truetype(FT_IT if italic else FT, int(sz))


SZ = int(T.get("size", 41))
f_big = font(SZ)
f_sub = font(SZ * 0.70, italic=True)
f_sup = font(SZ * 0.68)
f_tlab = font(SZ * 0.85)
f_tval = font(SZ * 1.07)


def rich_width(d, s):
    """量带 _{}/^{} 标记的文字宽度"""
    import re
    total, i = 0.0, 0
    pat = re.compile(r"([_^])\{([^}]*)\}")
    for mm in pat.finditer(s):
        total += d.textlength(s[i:mm.start()], font=f_big)
        total += d.textlength(mm.group(2), font=f_sub if mm.group(1) == "_" else f_sup)
        i = mm.end()
    return total + d.textlength(s[i:], font=f_big)


def rich_text(d, x, y, s, fill=DARK):
    import re
    pat = re.compile(r"([_^])\{([^}]*)\}")
    cx, i = x, 0
    for mm in pat.finditer(s):
        d.text((cx, y), s[i:mm.start()], font=f_big, fill=fill)
        cx += d.textlength(s[i:mm.start()], font=f_big)
        ff = f_sub if mm.group(1) == "_" else f_sup
        d.text((cx, y + (SZ * 0.32 if mm.group(1) == "_" else SZ * 0.07)),
               mm.group(2), font=ff, fill=fill)
        cx += d.textlength(mm.group(2), font=ff)
        i = mm.end()
    d.text((cx, y), s[i:], font=f_big, fill=fill)


# ---------- 面板与裁剪 ----------
def auto_crop(paths, pad=12):
    arr = np.asarray(Image.open(paths[-1]).convert("RGB"))
    ys, xs = np.where((arr < 250).any(axis=2))
    return (max(0, int(xs.min()) - pad), max(0, int(ys.min()) - pad),
            min(arr.shape[1], int(xs.max()) + pad + 1),
            min(arr.shape[0], int(ys.max()) + pad + 1))


PANELS = []
for key in ("left", "right"):
    p = cfg.get(key)
    if not p:
        continue
    pat = p.get("pattern", "f%03d.png")
    paths = [Path(p["frames_dir"]) / (pat % m) for m in range(N)]
    missing = [str(x) for x in paths if not x.exists()]
    if missing:
        raise FileNotFoundError("%s 缺帧：%s ...（共 %d）" % (key, missing[0], len(missing)))
    cr = p.get("crop")
    box = auto_crop(paths) if cr == "auto" else (tuple(cr) if cr else None)
    im = Image.open(paths[0]).convert("RGB")
    if box:
        im = im.crop(box)
    PANELS.append({"paths": paths, "box": box, "w0": im.size[0], "h0": im.size[1], "key": key})
    print(key, "frames", len(paths), "crop", box, "size", im.size, flush=True)

HC = int(cfg.get("content_height", 870))
GAP = int(cfg.get("gap", 36))
for p in PANELS:
    p["w"] = round(p["w0"] * HC / p["h0"])
WIDTHS = [p["w"] for p in PANELS]
W = sum(WIDTHS) + GAP * (len(PANELS) - 1)
ROWS = T.get("rows", []) if T.get("enabled", True) else []
TIME = (T.get("time") or {}) if T.get("enabled", True) else {}
DY = SZ + 22
YY = [24 + i * DY for i in range(len(ROWS) + 1)]
BAND = int(T["band"]) if T.get("band") else (YY[-1] + SZ + 28 if ROWS else 0)
W += W % 2
H = HC + BAND
H += H % 2

# ---------- 表格几何（按实测字宽，整体居中）----------
_m = ImageDraw.Draw(Image.new("RGB", (8, 8)))
COLS = T.get("columns", [])
COLORS = T.get("colors", ["#333333"] * len(COLS))
WV = max([_m.textlength(fmt % v, font=f_big)
          for r in ROWS for fmt in [r.get("fmt", "%.3f")]
          for arr in [SER.get(r["source"], [[0] * N])] for line in arr for v in line[:N]]
         or [_m.textlength("0.000", font=f_big)])
WL = max([rich_width(_m, r["label"]) for r in ROWS] or [0])
WT = _m.textlength(TIME.get("label", "T [min]"), font=f_tlab) if TIME.get("enabled") else 0
G1, G2 = 78, 78
SP = WV + 62
_total = (max(WT, 120) + G1 if TIME.get("enabled") else 0) + WL + G2 + (len(COLS) - 1) * SP + WV
X0 = round((W - _total) / 2)
XT = X0
XL = XT + (max(WT, 120) + G1 if TIME.get("enabled") else 0)
CX = [round(XL + WL + G2 + WV / 2 + i * SP) for i in range(len(COLS))]
print("canvas", (W, H), "band", BAND, "XT/XL/CX", XT, XL, CX, flush=True)


def table(cv, m):
    d = ImageDraw.Draw(cv)
    if TIME.get("enabled"):
        d.text((XT, YY[0] + 4), TIME.get("label", "T [min]"), font=f_tlab, fill=GREY)
        d.text((XT, YY[1] - 3), TIME.get("fmt", "%03d") % m, font=f_tval, fill=DARK)
    for i, c in enumerate(COLS):
        col = tuple(int(COLORS[i].lstrip("#")[j:j + 2], 16) for j in (0, 2, 4))
        d.text((CX[i], YY[0]), c, font=f_big, fill=col, anchor="mt")
    for ri, r in enumerate(ROWS):
        rich_text(d, XL, YY[ri + 1], r["label"])
        arr = SER.get(r["source"])
        if not arr:
            continue
        fmt = r.get("fmt", "%.3f")
        for i in range(min(len(COLS), len(arr))):
            d.text((CX[i], YY[ri + 1]), fmt % arr[i][m], font=f_big, fill=DARK, anchor="mt")


def compose(m):
    cv = Image.new("RGB", (W, H), "white")
    x = 0
    for p in PANELS:
        im = Image.open(p["paths"][m]).convert("RGB")
        if p["box"]:
            im = im.crop(p["box"])
        im = im.resize((p["w"], HC), Image.LANCZOS)
        cv.paste(im, (x, BAND))
        if p["key"] == "left":
            ImageDraw.Draw(cv).rectangle([x, BAND, x + p["w"] - 1, BAND + HC - 1],
                                         outline=(40, 44, 50), width=2)
        x += p["w"] + GAP
    if ROWS:
        table(cv, m)
    return cv


if a.test:
    for m in cfg.get("probe_frames", [0, 31, 79, 124]):
        compose(m).save(OUT / ("_probe_%03d.png" % m))
        print("probe", m, flush=True)
    raise SystemExit(0)

FR = OUT / "_frames"
FR.mkdir(exist_ok=True)
imgs = []
for m in range(N):
    im = compose(m)
    im.save(FR / ("f_%03d.png" % m))
    imgs.append(im)
    if m % 25 == 0:
        print("frame", m, flush=True)
for k in range(1, HOLD + 1):
    src = FR / ("f_%03d.png" % (N - 1))
    shutil.copyfile(src, FR / ("f_%03d.png" % (N - 1 + k)))
    imgs.append(imgs[-1])

if cfg.get("make_mp4", True):
    even = [im.crop((0, 0, im.size[0], im.size[1] - im.size[1] % 2)) for im in imgs]
    fr = Fraction(1000, int(MS))
    mp4 = OUT / cfg.get("mp4_name", "animation.mp4")
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-framerate",
           "%d/%d" % (fr.numerator, fr.denominator), "-i", str(FR / "f_%03d.png"),
           "-c:v", "libx264", "-preset", "slow", "-crf", "18",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(mp4)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    print("mp4 rc", r.returncode, r.stderr[-300:] if r.returncode else "",
          round(mp4.stat().st_size / 1e6, 2), "MB", flush=True)

if cfg.get("make_gif", True):
    GW = int(cfg.get("gif_width", 900))
    small = [im.resize((GW, round(im.size[1] * GW / im.size[0])), Image.LANCZOS) for im in imgs]
    pal = small[N // 2].quantize(colors=int(cfg.get("gif_colors", 160)), method=Image.MEDIANCUT)
    frames = [s.quantize(palette=pal, dither=Image.NONE) for s in small]
    gif = OUT / cfg.get("gif_name", "animation.gif")
    frames[0].save(gif, save_all=True, append_images=frames[1:], duration=int(MS),
                   loop=0, optimize=True, disposal=2)
    print("gif", round(gif.stat().st_size / 1e6, 2), "MB", small[0].size, flush=True)

if not cfg.get("keep_frames", False):
    shutil.rmtree(FR, ignore_errors=True)
