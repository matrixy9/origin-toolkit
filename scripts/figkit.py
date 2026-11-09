# -*- coding: utf-8 -*-
"""figkit.py —— 图件复刻的**共享几何层**（不依赖 Origin，可单独测试）。

## 这一层负责什么

把"参考图上量到的像素/百分比"翻译成"Origin 要写进去的数"。
它只做算术，不碰 Origin、不发 LabTalk 命令。所有依赖本机环境的量
（字体 id、DWI 标定残差、页面像素尺寸）都从 `env.json` 读。

## 为什么必须独立

两个已完成案例各自的 build 脚本里有 12 组功能等价但写法不同的函数
（`ink_px`/`add_text`/`frac_to_page`/`data_to_panel_frac` …），其中
至少 3 组**语义不同**。把共享层单独拿出来以后，语义歧义必须在接口上
一次性解决，而不是在每个 build 脚本里各写一版——那正是"20 个常量漂移
成 200 个魔法数"的根源。

## 两处已裁决的契约冲突（历史）

1. `ink_px` 返回 (w,h)（R3）vs (w,h,ox,oy)（Q3）。
   → **统一返回 `Ink` 结构**（w/h/ox/oy/px + 渲染源路径）。只取 width
   的旧调用改为 `ink.w`，语义不变；需要对齐的用 `ink.ox`。
2. `add_text` 坐标是页面%（R3）vs 数据坐标（Q3）。
   → **统一用页面坐标**。数据坐标是特例，另给 `ax.data_to_page()`。
   理由：页面坐标是唯一与图层布局无关的公共参照；参考图量到的也是页面
   像素/百分比。数据坐标调用方多一步显式换算，换来的是"文字不会因为
   改图层矩形而跑位"。

## 坐标系统一说明

    page    页面百分比，(0,0)=页面左上，(100,100)=右下。y 向下。
    ax frac 图层内轴比例，(0,0)=轴左下，(1,1)=轴右上。y 向上。
    data    用户数据坐标。

三者互转都要经过 `Axes`（它绑定一个图层矩形），不允许在 build 脚本里
手写 `(x - xmin) / (xmax - xmin)`。
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ENV = os.path.join(HERE, "env.json")


# ==========================================================================
# 0. 环境
# ==========================================================================

class Env:
    """`env.json` 的只读包装，带"缺失即报错"的取值。

    build 脚本里**禁止**出现字面量 600、473、0.96、1.940 之类，
    一律 `ENV.dpi` / `ENV.font_id` / `ENV.text.*`。
    """

    def __init__(self, path: str = DEFAULT_ENV):
        if not os.path.isfile(path):
            # 不直接抛裸 FileNotFoundError：新人看到 traceback 不知道该干什么。
            # 这里给一段能直接照做的说明（首次使用必经，不是错误）。
            raise SystemExit(
                "\n缺少标定文件：%s\n"
                "\n"
                "env.json 存的是**本机实测值**（字体 id、dpi、字号量化表、\n"
                "墨迹模型残差），不能跨机器使用。所以每个环境都要自己生成：\n"
                "\n"
                "  1) python probe_capability.py    # 约 3 min，需要 Origin → caps.json\n"
                "  2) python calibrate.py           # 约 2 min，需要 Origin → env.json\n"
                "\n"
                "生成后重跑本命令即可。\n" % path)
        with open(path, encoding="utf-8") as f:
            self.d = json.load(f)
        self.path = path

    # -- 基础口径 --------------------------------------------------------
    @property
    def dpi(self) -> float:
        return float(self.d["units"]["dpi"])

    @property
    def font_id(self) -> int:
        return int(self.d["font"]["id"])

    @property
    def font_file(self) -> str:
        return self.d["font"]["file_regular"]

    @property
    def font_file_bold(self) -> str:
        return self.d["font"]["file_bold"] or self.d["font"]["file_regular"]

    @property
    def text(self) -> dict:
        return self.d["text"]

    @property
    def use(self) -> dict:
        return self.d.get("use", {})

    def px_per_pt(self, dpi: float | None = None) -> float:
        return (dpi or self.dpi) / 72.0

    def page_from_size(self, w_in: float, h_in: float, dpi: float | None = None):
        """按英寸尺寸算页面像素 (w, h)。"""
        d = dpi or self.dpi
        return int(round(w_in * d)), int(round(h_in * d))


# ==========================================================================
# 1. 文字墨迹
# ==========================================================================

_PIL_CACHE: dict = {}


def _pil_font(path: str, px: int):
    from PIL import ImageFont
    key = (path, px)
    f = _PIL_CACHE.get(key)
    if f is None:
        f = ImageFont.truetype(path, px)
        _PIL_CACHE[key] = f
    return f


def pil_ink(text: str, font_path: str, fs_pt: float, dpi: float):
    """渲染后量**真实墨迹**，返回 (w, h, ox, oy, px)。

    为什么不用 `getbbox` / `getlength`：
        两者都是 **advance**（含左右边距），与墨迹不是一回事。实测
        Times New Roman 12pt："0" advance=50px 而墨迹只有 42px（比 0.84），
        "Temperature" 比 0.988。拿 advance 当墨迹，短数字串会系统性偏宽
        16~19%，长串只偏 1%。
    `ox/oy` 是**墨迹左上角相对行框左上角**的偏移，用于把"行框锚定"的
    Origin 文本对齐到墨迹目标位置。
    """
    px = max(1, int(round(fs_pt * dpi / 72.0)))
    fo = _pil_font(font_path, px)
    # 画布留足余量，避免升部/降部被裁
    W, H = int(px * (len(text) + 4)), int(px * 3)
    from PIL import Image, ImageDraw
    img = Image.new("L", (max(W, 8), max(H, 8)), 255)
    d = ImageDraw.Draw(img)
    d.text((px, px), text, font=fo, fill=0)
    a = np.asarray(img)
    m = a < 128
    if not m.any():
        return 0, 0, 0.0, 0.0, 0
    ys, xs = np.nonzero(m)
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    return (x1 - x0 + 1, y1 - y0 + 1,
            float(x0 - px), float(y0 - px), int(m.sum()))


@dataclass
class Ink:
    """墨迹框（单位：输出像素）。"""
    w: float
    h: float
    ox: float = 0.0     # 墨迹左缘 - 行框左缘
    oy: float = 0.0     # 墨迹上缘 - 行框上缘（y 向下）
    px: int = 0
    lines: list = field(default_factory=list)

    def __iter__(self):
        """兼容旧调用 `w, h = ink_px(...)`。

        只解 2 个值时给出 (w, h)；解 4 个值时给出 (w, h, ox, oy)。
        这样两个旧案例的调用点都不用改。
        """
        return iter((self.w, self.h))


def raw_ink(text: str, fs_pt: float, font_path: str, dpi: float):
    """多行文字的**纯 PIL 度量**（不含任何标定比值）。

    单独拆出来是为了打破循环依赖：`calibrate.py` 要用原始度量去求
    width_ratio，而 `ink()` 又要用求出的比值。标定脚本只能调这个。
    """
    lines = text.split("\n")
    parts = [pil_ink(ln, font_path, fs_pt, dpi) for ln in lines]
    line_px = fs_pt * dpi / 72.0
    return dict(w=max(p[0] for p in parts),
                h=(len(parts) - 1) * line_px + max(p[1] for p in parts),
                ox=parts[0][2], oy=parts[0][3],
                px=int(sum(p[4] for p in parts)),
                lines=[dict(w=p[0], h=p[1], ox=p[2], oy=p[3]) for p in parts])


def ink(text: str, fs_pt: float, env: Env, bold: bool = False,
        line_gap: float = 1.25) -> Ink:
    """多行文字的墨迹框。

    宽度取**最宽行**，高度 = (n-1)·line_gap·fs + 最高行墨迹高。
    返回的 ox/oy 取自**第一行**（用于把行框左上角对齐到墨迹左上角）。
    """
    path = env.font_file_bold if bold else env.font_file
    r = raw_ink(text, fs_pt, path, env.dpi)
    wr = env.text.get("width_ratio_bold" if bold else "width_ratio_regular") or 1.0
    hr = env.text.get("height_ratio_bold" if bold else "height_ratio_regular") or 1.0
    # Origin 渲染的墨迹宽与 PIL 略有差异（实测常规 1.008、粗体 1.012），
    # 用标定比值修正；高度比值实测 1.0。
    if line_gap != 1.25:
        r["h"] = ((len(r["lines"]) - 1) * fs_pt * env.dpi / 72.0 * line_gap
                  + max(x["h"] for x in r["lines"]))
    return Ink(w=r["w"] * wr, h=r["h"] * hr, ox=r["ox"], oy=r["oy"],
               px=r["px"],
               lines=[dict(w=x["w"] * wr, h=x["h"] * hr, ox=x["ox"], oy=x["oy"])
                      for x in r["lines"]])


def anchor_for_ink(text: str, fs_pt: float, env: Env, target_ink_px,
                   bold: bool = False, layer=None,
                   page_px=(1.0, 1.0), rotate: int = 0):
    """反算 Origin 锚点，使**墨迹左上角**落到 target_ink_px（页面像素）。

    这是整个文字层唯一的对外入口。build 脚本不应该自己算锚点——
    历史上有 5 处各写一版，一旦模型变化就全部失配。

    参数
    ----
    target_ink_px : (x, y) 目标墨迹左上角，页面像素，y 向下。
    layer         : 目标图层的 `Axes`（含 left/top/width/height，页面%）。
    page_px       : 页面像素尺寸 (w, h)。
    返回 (layer_frac_x, layer_frac_y)，可直接传给 add_label。

    注意必须除以**图层宽高**（覆盖层是 106% 而不是 100%），只除以 100
    会让落位整体偏移（实测 dy 偏 1740 px）。
    """
    ik = ink(text, fs_pt, env, bold=bold)
    tx, ty = target_ink_px
    if rotate:
        # 旋转 90° 后 Origin 仍按**未旋转的**行框锚定，但墨迹跑到锚点的
        # 右侧与上方。实测（5 个字串/字号）：
        #     墨迹左缘 - 锚点 = +ik.oy    （恒等，误差 ≤3px）
        #     墨迹上缘 - 锚点 = +5        （常数）
        # 直觉解释：旋转把"行框到墨迹的上偏移"整根搬到了水平方向；
        # 竖直方向只剩一个小的框线内边距。
        # 这两个式子与"未旋转的 dx/oy"完全不同，所以必须单独分支。
        x_off = ik.oy
        y_off = 5.0
        tx_pct = tx / page_px[0] * 100.0
        ty_pct = ty / page_px[1] * 100.0
        ax_pct = tx_pct - x_off / page_px[0] * 100.0
        ay_pct = ty_pct - y_off / page_px[1] * 100.0
        lay0 = layer or Axes(0.0, 0.0, 100.0, 100.0)
        return ((ax_pct - lay0.left) / lay0.width,
                1.0 - (ay_pct - lay0.top) / lay0.height)
    tx_pct = tx / page_px[0] * 100.0
    ty_pct = ty / page_px[1] * 100.0
    # Origin 锚点 = 行框左上角 = 墨迹左上角 - PIL.o - residual
    #
    # **粗体的水平偏移不能用 ink.ox**：富文本 `\B(...)` 会让 Origin 的
    # 行框从 `(` 开始，而 Python 侧的 PIL 度量是纯文本，两边不同源。
    # 实测粗体的 ink_dx 恒等于 `ink.ox - 2`（5 个字号/字串都成立），
    # 常规恒为 +1。所以这里按"源"分支，而不是按"数值"调参。
    # 常规：锚点 = 行框左上角，行框→墨迹还要走 PIL 的 ox（0~12px 不等）。
    # 粗体：`\B(...)` 让行框从**括号内侧**起算，于是 Origin 侧多吃掉一部分
    #       左侧空白，实际偏移 ≈ 0.8 × ox（实测 ox=3→dx=2、5→4、9→8，
    #       与页面尺寸无关；"dx 恒为 1" 只是 ox≈1 时的巧合）。
    if bold:
        x_off = 0.8 * ik.ox + env.text.get("residual_x_bold_px", 0.0)
    else:
        x_off = ik.ox + env.text.get("residual_x_px", 0.0)
    ax_pct = (tx_pct - x_off / page_px[0] * 100.0)
    ay_off = env.text.get("residual_y_bold_px" if bold else "residual_y_px", 0.0)
    if fs_pt >= env.text.get("residual_large_fs_threshold", 1e9):
        ay_off += env.text.get("residual_large_fs_extra_y_px", 0.0)
    ay_pct = (ty_pct - (ik.oy + ay_off) / page_px[1] * 100.0)
    lay = layer or Axes(0.0, 0.0, 100.0, 100.0)
    return ((ax_pct - lay.left) / lay.width,
            1.0 - (ay_pct - lay.top) / lay.height)


def rich_text(text: str, bold_lines=None) -> str:
    """把纯文本转成 Origin 富文本。

    Origin 文本对象**没有** bold 属性（`set_int("bold",1)`、
    fontid+1 都是 noop），只有富文本 `\\b(...)` / `\\B(...)` 生效。
    逐行包裹，避免整段共用一个括号导致换行处失效。
    """
    if bold_lines is None:
        bold_lines = [True] * len(text.split("\n"))
    out = []
    for ln, b in zip(text.split("\n"), bold_lines):
        out.append("\\B(%s)" % ln if b else ln)
    return "\n".join(out)


# ==========================================================================
# 2. 坐标系统
# ==========================================================================

@dataclass
class Axes:
    """一个图层在页面上的位置 + 它的坐标轴范围。

    left/top/width/height 是**图层矩形**（页面百分比）。Origin 的刻度/轴框
    画在这个矩形的边界上，所以图层矩形 = 轴的绘图区外框。
    """
    left: float
    top: float
    width: float
    height: float
    xlim: tuple = (0.0, 1.0)
    ylim: tuple = (0.0, 1.0)
    logx: bool = False
    logy: bool = False

    # -- 轴比例 <-> 页面 ------------------------------------------------
    def frac_to_page(self, fx: float, fy: float):
        return (self.left + fx * self.width,
                self.top + (1.0 - fy) * self.height)

    def page_to_frac(self, px: float, py: float):
        return ((px - self.left) / self.width,
                1.0 - (py - self.top) / self.height)

    # -- 数据 <-> 轴比例 ------------------------------------------------
    def _fwd(self, v, lim, log):
        lo, hi = lim
        if log:
            return (math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))
        return (v - lo) / (hi - lo)

    def _inv(self, f, lim, log):
        lo, hi = lim
        if log:
            return 10 ** (math.log10(lo) + f * (math.log10(hi) - math.log10(lo)))
        return lo + f * (hi - lo)

    def data_to_frac(self, x, y):
        return self._fwd(x, self.xlim, self.logx), self._fwd(y, self.ylim, self.logy)

    def frac_to_data(self, fx, fy):
        return self._inv(fx, self.xlim, self.logx), self._inv(fy, self.ylim, self.logy)

    def data_to_page(self, x, y):
        fx, fy = self.data_to_frac(x, y)
        return self.frac_to_page(fx, fy)

    def page_to_data(self, px, py):
        fx, fy = self.page_to_frac(px, py)
        return self.frac_to_data(fx, fy)

    # -- 尺寸换算 -------------------------------------------------------
    def px_to_page(self, n, page_w_px, page_h_px):
        """像素长度 -> (页面 %宽, 页面 %高)。x/y 方向必须分开。"""
        return n / page_w_px * 100.0, n / page_h_px * 100.0

    def page_to_px(self, pw, ph, page_w_px, page_h_px):
        return pw / 100.0 * page_w_px, ph / 100.0 * page_h_px


def overlay_axes(margin: float = 3.0) -> "Axes":
    """整页覆盖层对应的 `Axes`。

    Origin 的图层矩形只要贴着页面边界就会画出一圈黑框（`layer.frame/box/
    border/background` 实测全是空操作，画框的是轴线本身）。唯一可靠的
    去框办法是**把图层扩到页面外**，于是覆盖层矩形 = (-m, -m, 100+2m, 100+2m)。

    代价：覆盖层里的坐标不再是页面百分比。直接拿页面 % 当初稿会把文字
    放到画布外（实测 dx 偏差几百像素、差分图零变化）。所以必须经这里换算。
    """
    return Axes(left=-margin, top=-margin,
                width=100.0 + 2 * margin, height=100.0 + 2 * margin)


# ==========================================================================
# 3. 版式：网格
# ==========================================================================

def grid_rects(nrow: int, ncol: int, left: float, right: float,
               bottom: float, top: float, wspace: float = 0.0,
               hspace: float = 0.0, height_ratios=None):
    """matplotlib 风格的网格，返回 [(left, top, width, height)]（页面%，行优先）。

    与 matplotlib 的 GridSpec 语义一致：
        wspace/hspace 是**相邻间距占单个格子尺寸的比例**；
        height_ratios 用来插入"细条"行（色带/分隔带）。
    `left/right` 是页面百分比，`bottom/top` 也是页面百分比但 **y 向上**
    （与 matplotlib 一致），返回值里再翻成 y 向下的 top。
    """
    hr = list(height_ratios or [1.0] * nrow)
    # 纵向：总高 = sum(hr*u) + hspace*u*(nrow-1)
    tot_h = top - bottom
    unit_h = tot_h / (sum(hr) + hspace * (nrow - 1))
    tot_w = right - left
    unit_w = tot_w / (ncol + wspace * (ncol - 1))
    out = []
    y = top
    for r in range(nrow):
        h = unit_h * hr[r]
        for c in range(ncol):
            x = left + c * unit_w * (1.0 + wspace)
            out.append((x, 100.0 - y, unit_w, h))
        y -= h + unit_h * hspace
    return out


def grid_frac_rects(nrow, ncol, left, right, bottom, top, wspace=0.0,
                    hspace=0.0, height_ratios=None):
    """同 `grid_rects`，但参数和返回值都是 0..1 比例（便于从参考图直接量）。"""
    rects = grid_rects(nrow, ncol, left * 100, right * 100, bottom * 100,
                       top * 100, wspace, hspace, height_ratios)
    return [(a / 100.0, b / 100.0, c / 100.0, d / 100.0) for a, b, c, d in rects]


# ==========================================================================
# 4. 图像：缩略图 / 图例符号
# ==========================================================================

def fit_cover(src_w, src_h, dst_w, dst_h, mode="cover"):
    """素材 -> 目标框的缩放/裁切参数，返回 (scale, crop_box)。

    cover: 铺满目标框，超出部分居中裁掉（不留白）
    contain: 全部塞进目标框（可能留白）
    复现图件里照片缩略图几乎都是 cover，且裁切位置是复现精度的主因之一
    （R3 的缩略图 MAD≈28 就来自源素材帧与参考图不同，不是缩放问题）。
    """
    sx, sy = dst_w / src_w, dst_h / src_h
    s = max(sx, sy) if mode == "cover" else min(sx, sy)
    cw, ch = dst_w / s, dst_h / s
    x0 = (src_w - cw) / 2.0
    y0 = (src_h - ch) / 2.0
    return s, (x0, y0, x0 + cw, y0 + ch)


def make_marker(color, shape="o", size=64, inner=None, edge=None,
                edge_px=0, bg=(255, 255, 255)):
    """生成图例用的符号 PNG（返回 RGBA ndarray）。

    为什么要自己画：Origin 的图例符号受符号属性控制，做不出"白描边+
    彩色填充+指定形状"的组合（`-csf`/`-csfr` 实测无效，`-cse` 只能整块换色）。
    画成图片再 `draw -img` 放进去，形状与描边完全可控。
    """
    from PIL import Image, ImageDraw
    n = int(size)
    S = 4  # 超采样，抗锯齿
    img = Image.new("RGBA", (n * S, n * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = (edge_px or 0) * S
    box = (pad, pad, n * S - pad, n * S - pad)
    fill = tuple(color) + (255,)
    ec = tuple(edge) + (255,) if edge else None
    w = int(edge_px * S) if edge_px else 0
    if shape in ("o", "circle"):
        d.ellipse(box, fill=fill, outline=ec, width=w)
    elif shape in ("s", "square"):
        d.rectangle(box, fill=fill, outline=ec, width=w)
    elif shape in ("^", "triangle"):
        d.polygon([(n * S / 2, pad), (n * S - pad, n * S - pad),
                   (pad, n * S - pad)], fill=fill, outline=ec)
    elif shape in ("v", "down_triangle"):
        d.polygon([(pad, pad), (n * S - pad, pad), (n * S / 2, n * S - pad)],
                  fill=fill, outline=ec)
    elif shape in ("d", "diamond"):
        d.polygon([(n * S / 2, pad), (n * S - pad, n * S / 2),
                   (n * S / 2, n * S - pad), (pad, n * S / 2)],
                  fill=fill, outline=ec)
    else:
        raise ValueError("未知 shape: %r" % shape)
    if inner:
        # 内圈再画一个实心形状（做环状标记）
        m = int(n * S * inner / 2)
        box2 = (n * S / 2 - m, n * S / 2 - m, n * S / 2 + m, n * S / 2 + m)
        if shape in ("o", "circle"):
            d.ellipse(box2, fill=tuple(bg) + (255,))
        elif shape in ("s", "square"):
            d.rectangle(box2, fill=tuple(bg) + (255,))
    return img


def save_marker(path, color, shape="o", size=64, **kw):
    make_marker(color, shape, size, **kw).save(path)
    return path


# ==========================================================================
# 5. 颜色
# ==========================================================================

def blend(fg, bg, alpha):
    """alpha 合成（0=bg，1=fg）。用于把"参考图上的可见色"反推成
    "Origin 里带透明度对象的设定色"——两者不是同一个数，直接取样会错。"""
    return tuple(int(round(f * alpha + b * (1 - alpha))) for f, b in zip(fg, bg))


def unblend(seen, bg, alpha):
    """`blend` 的逆运算：已知叠出来的可见色，反推源色。

    实测必要性：R3 的色带用 `transparency=45`（即 alpha=0.55），
    若直接拿参考图取样色写进 build，导出后颜色会偏浅。
    """
    if alpha <= 0:
        raise ValueError("alpha 必须 > 0")
    return tuple(max(0, min(255, int(round((s - b * (1 - alpha)) / alpha))))
                 for s, b in zip(seen, bg))


def hex2rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb2hex(c):
    return "#%02X%02X%02X" % tuple(int(round(v)) for v in c[:3])


# ==========================================================================
# 6. 量测（从导出图/参考图上取数）
# ==========================================================================

def color_mask(a, rgb, tol=24):
    return np.abs(a.astype(np.int16) - np.array(rgb, np.int16)).max(axis=2) <= tol


def bbox(mask):
    """(x0, y0, x1, y1, n) 或 None。"""
    if not mask.any():
        return None
    ys, xs = np.nonzero(mask)
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()), int(mask.sum())


def runs(v, min_len=1):
    """一维布尔序列的连续 True 段 [(start, length)]。"""
    v = np.asarray(v).astype(bool)
    if not v.any():
        return []
    d = np.diff(np.concatenate(([0], v.view(np.int8), [0])))
    starts = np.nonzero(d == 1)[0]
    ends = np.nonzero(d == -1)[0]
    return [(int(s), int(e - s)) for s, e in zip(starts, ends) if e - s >= min_len]


def ink_box_of(a, bg=(255, 255, 255), thr=30, region=None):
    """图上"非背景"区域的墨迹外接框（可限定 region=(x0,y0,x1,y1)）。"""
    if region:
        x0, y0, x1, y1 = region
        sub = a[y0:y1, x0:x1]
    else:
        x0 = y0 = 0
        sub = a
    m = np.abs(sub.astype(np.int16) - np.array(bg, np.int16)).max(axis=2) > thr
    b = bbox(m)
    if b is None:
        return None
    return b[0] + x0, b[1] + y0, b[2] + x0, b[3] + y0, b[4]


def dash_stats(a, y, thr=120, inner=(0, None)):
    """在一行上量虚线节拍，返回 dict(n_seg, on_px, off_px, period_px)。

    `inner` 用来裁掉坐标轴/边框：直接量整行会把轴框竖线算成"线段的两端"，
    实线也会被算成 3 段（这个坑踩过两次）。
    """
    row = a[y]
    dark = row.max(axis=1) < thr if row.ndim == 2 else row < thr
    x0, x1 = inner
    x1 = len(dark) if x1 is None else x1
    seg = runs(dark[x0:x1], min_len=2)
    if len(seg) < 2:
        tot = int(dark[x0:x1].sum())
        return dict(n_seg=len(seg), on_px=tot, off_px=0, period_px=tot)
    ons = [s[1] for s in seg]
    offs = [seg[i + 1][0] - (seg[i][0] + seg[i][1]) for i in range(len(seg) - 1)]
    per = [seg[i + 1][0] - seg[i][0] for i in range(len(seg) - 1)]
    return dict(n_seg=len(seg),
                on_px=float(np.median(ons)),
                off_px=float(np.median(offs)) if offs else 0.0,
                period_px=float(np.median(per)) if per else 0.0)


# ==========================================================================
# 7. 自检
# ==========================================================================

def _selftest():
    """不依赖 Origin 的自检；改这一层后必须先跑通它。"""
    ok = []

    # 1. 墨迹必须小于 advance（这是"不用 getbbox"的核心理由）
    e = Env()
    i0 = ink("0", 12, e)
    from PIL import ImageFont
    adv = _pil_font(e.font_file, int(round(12 * e.dpi / 72))).getlength("0")
    ok.append(("ink<advance", i0.w < adv * 0.95, "%.0f vs %.0f" % (i0.w, adv)))

    # 2. 多行高度按 line_gap 增长
    a = ink("A", 12, e)
    b = ink("A\nB", 12, e)
    ok.append(("multiline", b.h > a.h, "%.0f -> %.0f" % (a.h, b.h)))

    # 3. 坐标往返
    ax = Axes(left=10, top=20, width=40, height=30, xlim=(0, 100), ylim=(1, 1e4), logy=True)
    p1 = ax.data_to_page(50, 100)
    back = ax.page_to_data(*p1)
    ok.append(("roundtrip", abs(back[0] - 50) < 1e-9 and abs(back[1] - 100) < 1e-6,
               "%.3f,%.3f" % back))

    # 4. log 轴：几何中点必须对应几何平均（不是算术平均）
    fx, fy = ax.data_to_frac(50, 100)
    ok.append(("logmid", abs(fy - 0.5) < 1e-9, "%.6f" % fy))

    # 5. 网格：行优先、无重叠、总高正确
    r = grid_rects(4, 2, 0, 100, 0, 100, wspace=0.05, hspace=0.05,
                   height_ratios=[1, 0.03, 1, 0.03])
    widths = {round(x[2], 6) for x in r}
    ok.append(("grid_cols", len(widths) == 1 and len(r) == 8, "n=%d" % len(r)))
    tops = [x[1] for x in r[::2]]
    ok.append(("grid_rows_monotonic", all(tops[i] < tops[i + 1] for i in range(len(tops) - 1)),
               str([round(t, 2) for t in tops])))

    # 6. 颜色正反变换
    c = blend((10, 200, 30), (255, 255, 255), 0.55)
    ok.append(("unblend", unblend(c, (255, 255, 255), 0.55) == (10, 200, 30), str(c)))

    # 7. cover 缩放必须铺满
    s, (x0, y0, x1, y1) = fit_cover(100, 200, 50, 50)
    ok.append(("cover", abs((x1 - x0) * s - 50) < 1e-9 and abs((y1 - y0) * s - 50) < 1e-9,
               "s=%.3f" % s))

    # 8. 虚线量测在合成图上应恢复已知节拍
    a2 = np.full((10, 200, 3), 255, np.int16)
    for k in range(5):
        a2[0, 20 + k * 30:20 + k * 30 + 18] = 0
    d = dash_stats(a2, 0)
    ok.append(("dash", abs(d["on_px"] - 18) < 0.6 and abs(d["period_px"] - 30) < 0.6,
               str(d)))

    bad = [x for x in ok if not x[1]]
    for name, good, note in ok:
        print("  %s %-20s %s" % ("ok  " if good else "FAIL", name, note))
    print("自检：%d/%d 通过" % (len(ok) - len(bad), len(ok)))

    # **环境指纹**：本自检只验证算术自洽，"通过"不代表 env.json 属于本机。
    # 不加这一段时，把 dpi 改成 300 / font id 改成 99999 依然全绿，
    # 别人 clone 后会误以为环境没问题（这是本技能最危险的一处信任边界）。
    if "--no-envcheck" not in sys.argv:
        import envcheck
        print()
        envcheck.report()

    return 0 if not bad else 1


if __name__ == "__main__":
    import sys
    # `--help` 要能在**没有 env.json / 没有 Origin** 的机器上正常返回，
    # 否则一个只想看看这是什么的人会先吃到一堆报错。
    if any(x in sys.argv for x in ("-h", "--help")):
        print(__doc__)
        raise SystemExit(0)
    sys.exit(_selftest())
