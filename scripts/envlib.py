# -*- coding: utf-8 -*-
"""envlib —— Origin 复刻的底层原语库（探测/标定/build 共用）。

只放"跨图同构"的低层操作：起 Origin、建页、导出、量墨迹、量线段、量色块。
不放任何图专属常量；所有数值都来自 env.json / profile.json。

设计约束（来自两张真实图的经验）：
  * 每次探测都只做**一次增量改动**，用"改前/改后差分"定位墨迹，避免背景污染。
  * PNG 导出取固定像素宽度，dpi = out_w / page_w_in，用像素而非"点"做单位。
  * 报错一律打印而不是抛出，探测脚本要能跑完全部用例。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# --------------------------------------------------------------------------
# 进程
# --------------------------------------------------------------------------

ORIGIN_EXE = "Origin64.exe"


def kill_origin(quiet: bool = True) -> None:
    """清掉僵尸 Origin。不清理会连到旧实例，导致"改了没生效"的假象。"""
    try:
        subprocess.run(["taskkill", "/F", "/IM", ORIGIN_EXE],
                       capture_output=True, timeout=30)
    except Exception as e:                                    # pragma: no cover
        if not quiet:
            print("  !! taskkill:", e)
    time.sleep(1.5)


def start(show: bool = False):
    """拉起 Origin 并返回 originpro 模块（不清进程，由调用方决定）。"""
    import originpro as op
    op.set_show(show)
    return op


# --------------------------------------------------------------------------
# 页面
# --------------------------------------------------------------------------

def set_page(op, gp, w_in: float, h_in: float, attempts: int = 30):
    """设置页面尺寸并循环重试到生效。

    Origin 会按纵横比吸附，且尺寸只能按 0.01 in 量化，单次 Put 常常不生效。
    返回 (实际 w, 实际 h, 尝试次数)。
    """
    w = h = -1.0
    for i in range(attempts):
        try:
            gp.obj.SetUnits(0)
        except Exception:
            pass
        gp.obj.PutWidth(w_in)
        gp.obj.PutHeight(h_in)
        time.sleep(0.03)
        gp.obj.PutWidth(w_in)
        gp.obj.PutHeight(h_in)
        w, h = gp.obj.GetWidth(), gp.obj.GetHeight()
        if abs(w / w_in - 1) < 2e-3 and abs(h / h_in - 1) < 2e-3:
            return w, h, i + 1
    return w, h, attempts


def new_page(op, name: str, w_in: float, h_in: float, bare: bool = True):
    """新建一张干净页面：单图层铺满整页、坐标 0..1、无轴无框。

    bare=True 时把图层扩到页面外 3%，使 Origin 的图层黑框落到画布外
    （这是"导出图四周没有多余黑框"的唯一可靠办法）。
    """
    op.new()
    gp = op.new_graph(name)
    w, h, n = set_page(op, gp, w_in, h_in)
    gl = gp[0]
    if bare:
        op.lt_exec("layer.left=-3;layer.top=-3;layer.width=106;layer.height=106;")
        op.lt_exec("layer.x.show=0;layer.y.show=0;"
                   "layer.x.showaxes=0;layer.y.showaxes=0;"
                   "layer.x.ticks=0;layer.y.ticks=0;")
        op.lt_exec("layer.x.type=1;layer.x.from=0;layer.x.to=1;"
                   "layer.y.type=1;layer.y.from=0;layer.y.to=1;")
        # 图层黑框不在 layer.frame/box/border/background 上（实测四项全空操作），
        # 真正画框的是轴线本身；所以 bare 页必须靠"图层扩到画布外"来隐藏。
    return gp, gl, dict(w_in=w, h_in=h, attempts=n)


# --------------------------------------------------------------------------
# 导出与像素量测
# --------------------------------------------------------------------------

def shot(gp, path: str, out_w: int, out_h: int = None) -> np.ndarray:
    """导出 PNG（固定像素宽）并读回 RGB int16 数组。

    **`save_fig` 只认 width，高度由内容决定**。页面里只要有对象超出页边界
    （`make_bare()` 就是故意把图层扩到页外的），导出图就会比页面更高：
    实测 8.00x5.60 in @600dpi 应得 4800x3360，实际导出 4800x**3403**。

    后果很隐蔽：`qa_compare` 比尺寸时报 DIFF，而且后续所有按页面像素算的
    坐标都会整体偏移（轴框 B 从 3094 变成 3138）。

    给 `out_h` 时用 PIL 裁到页面尺寸（超出部分本来就在页外，属于不该
    出现在成品里的内容）。不给则保持旧行为，两个已有案例不受影响。
    """
    gp.activate()
    dst = os.path.abspath(path)
    gp.save_fig(dst, type="png", width=int(out_w))
    if out_h:
        with Image.open(dst) as im:
            if im.height != int(out_h):
                im.convert("RGB").crop(
                    (0, 0, im.width, int(out_h))).save(dst)
    return np.asarray(Image.open(dst).convert("RGB")).astype(np.int16)


def diff_mask(a: np.ndarray, b: np.ndarray, thr: int = 30) -> np.ndarray:
    """两帧的差分掩膜（增量改动的墨迹）。"""
    return np.abs(a - b).max(axis=2) > thr


def ink_bbox(mask: np.ndarray, margin: int = 0):
    """掩膜的墨迹外接框 (x0,y0,x1,y1,area)；空返回 None。"""
    m = mask
    if margin:
        m = m.copy()
        m[:margin, :] = False
        m[-margin:, :] = False
        m[:, :margin] = False
        m[:, -margin:] = False
    if not m.any():
        return None
    ys, xs = np.nonzero(m)
    return (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()), int(m.sum()))


def color_bbox(a: np.ndarray, rgb, tol: int = 24, region=None):
    """按颜色找外接框（用于色带/符号/线的取样）。"""
    sub = a
    off = (0, 0)
    if region:
        x0, y0, x1, y1 = region
        sub = a[y0:y1, x0:x1]
        off = (x0, y0)
    m = np.abs(sub - np.array(rgb, dtype=np.int16)).max(axis=2) <= tol
    if not m.any():
        return None
    ys, xs = np.nonzero(m)
    return (int(xs.min()) + off[0], int(ys.min()) + off[1],
            int(xs.max()) + off[0], int(ys.max()) + off[1], int(m.sum()))


def runs_1d(v: np.ndarray):
    """一维布尔序列的连续段 [(start, length), ...]。用于量虚线节拍。"""
    out, cur, start = [], 0, None
    for i, x in enumerate(v):
        if x:
            if cur == 0:
                start = i
            cur += 1
        elif cur:
            out.append((start, cur))
            cur = 0
    if cur:
        out.append((start, cur))
    return out


# --------------------------------------------------------------------------
# 字体与文字度量
# --------------------------------------------------------------------------

_FONT_CACHE: dict = {}
_FONT_INDEX: dict = {}


def _font_index() -> dict:
    """family -> {regular, bold, italic, bold_italic} -> 绝对路径。

    先读 Windows 字体注册表（HKCU/HKLM，含用户级安装），失败再扫字体目录。
    注册表里的名字形如 "Times New Roman (TrueType)"，值是不带目录的文件名。
    不硬编码任何字体文件名：换机/换语言版 Windows 结果不同是正常的。
    """
    global _FONT_INDEX
    if _FONT_INDEX:
        return _FONT_INDEX
    fonts_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    user_dir = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                            "Microsoft", "Windows", "Fonts")
    raw = []
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for sub in (r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts",
                        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Fonts"):
                try:
                    k = winreg.OpenKey(hive, sub)
                except OSError:
                    continue
                i = 0
                while True:
                    try:
                        name, val, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    raw.append((name, val))
                    i += 1
    except Exception:
        pass
    for base_dir in (fonts_dir, user_dir):
        if base_dir and os.path.isdir(base_dir):
            for fn in os.listdir(base_dir):
                if fn.lower().endswith((".ttf", ".ttc", ".otf")):
                    raw.append((fn, fn))
    for name, val in raw:
        fn = os.path.basename(str(val))
        path = None
        for d in (fonts_dir, user_dir):
            if d and os.path.isfile(os.path.join(d, fn)):
                path = os.path.join(d, fn)
                break
        if path is None:
            continue
        fam = re.sub(r"\s*\((TrueType|OpenType|All Res|PostScript|VGA)\)\s*$", "",
                     str(name), flags=re.I)
        fam = os.path.splitext(re.sub(r"\s*\d+$", "", fam))[0]
        low = fam.lower()
        style = "regular"
        if low.endswith(" bold italic") or low.endswith(" bolditalic"):
            style, low = "bold_italic", low.replace(" bold italic", "").replace(" bolditalic", "")
        elif low.endswith(" bold") or low.endswith(" boldmt"):
            style, low = "bold", re.sub(r" bold(mt)?$", "", low)
        elif low.endswith(" italic") or low.endswith(" oblique"):
            style, low = "italic", re.sub(r" (italic|oblique)$", "", low)
        elif low.endswith(" light"):
            style, low = "light", low[:-6]
        _FONT_INDEX.setdefault(low.strip(), {}).setdefault(style, path)
    return _FONT_INDEX


def find_font_file(family: str, bold: bool = False, italic: bool = False):
    """按族名 + 字形取字体文件绝对路径；找不到返回 None（不抛异常）。"""
    idx = _font_index()
    key = family.lower().strip()
    if key not in idx:
        alt = [k for k in idx if key in k]
        if not alt:
            return None
        key = sorted(alt, key=len)[0]
    style = ("bold_italic" if bold and italic else
             "bold" if bold else
             "italic" if italic else "regular")
    variants = idx[key]
    for s in (style, "regular", "bold", "italic", "bold_italic", "light"):
        if s in variants:
            return variants[s]
    return None


def list_font_families():
    return sorted(_font_index().keys())


def pil_font(path: str, px: int):
    key = (path, int(px))
    f = _FONT_CACHE.get(key)
    if f is None:
        f = ImageFont.truetype(path, int(px))
        _FONT_CACHE[key] = f
    return f


def pil_ink(text: str, font_path: str, fs_pt: float, dpi: float) -> dict:
    """用"实际渲染后量非白像素"的方式取墨迹框。

    为什么不用 getbbox：它给的是**advance 宽度**，对数字/窄字形会高估
    （实测 "0" 12pt：getbbox=50px，实际墨迹=42px，比 0.84）。用渲染量测
    才能和 Origin 的落位语义对齐。
    """
    px = int(round(fs_pt * dpi / 72.0))
    f = pil_font(font_path, px)
    pad = int(px * 1.2) + 8
    w = int(len(text) * px * 1.6) + 2 * pad
    h = int(px * 3) + 2 * pad
    im = Image.new("L", (max(w, 32), h), 255)
    ImageDraw.Draw(im).text((pad, pad), text, font=f, fill=0)
    a = np.asarray(im)
    ys, xs = np.nonzero(a < 128)
    if not len(xs):
        return dict(w=0, h=0, left=0, top=0, px=px,
                    advance=(f.getbbox(text)[2] - f.getbbox(text)[0]))
    return dict(w=int(xs.max() - xs.min() + 1), h=int(ys.max() - ys.min() + 1),
                left=int(xs.min() - pad), top=int(ys.min() - pad), px=px,
                advance=int(f.getbbox(text)[2] - f.getbbox(text)[0]))


# --------------------------------------------------------------------------
# 图形对象
# --------------------------------------------------------------------------

def find_obj(layer, name: str):
    """按名取图形对象。

    注意：本版 originpro 的 `GraphObjects["name"]`（__getitem__）恒返回 None，
    必须遍历集合比较 GetName()，或使用 `GraphObjects("name")`（__call__）。
    """
    try:
        o = layer.obj.GraphObjects(name)
        if o is not None:
            return o
    except Exception:
        pass
    try:
        for o in layer.obj.GraphObjects:
            if o.GetName().upper() == name.upper():
                return o
    except Exception:
        pass
    return None


def obj_names(layer):
    try:
        return [o.GetName() for o in layer.obj.GraphObjects]
    except Exception:
        return []


def find_plot(layer, name: str):
    for p in layer.plot_list():
        try:
            if p.get_str("name") == name:
                return p
        except Exception:
            pass
    return None
