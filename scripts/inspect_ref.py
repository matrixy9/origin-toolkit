# -*- coding: utf-8 -*-
"""inspect_ref.py —— 从参考图自动量出 `profile.json` 的 measured 段
（不含任何 Origin 依赖）。

## 为什么需要这一步

`build.py` 不该自己去猜参考图：颜色从哪取样、面板边界在哪、字号多大，
每张图都要重做一遍判断，且**模型看不见图**、只能靠数字。把"看图"这件事
一次性固化成可复现的测量，后面每次构建/验收都在同一套坐标里说话。

## 输出分两块

    profile.measured    程序量出来的（可复现、可 diff）
    profile.assumed     程序判不出来、由人或 agent 补的（明确标注"未验证"）

这条分界是刻意设计的：**任何自动测量都可能错**，错的时候必须能一眼看出
"这个数是量的还是猜的"。历史上 R3 的缩略图源帧差异（MAD≈28）就是因为
把"猜的"当成了"量的"，一直到最后一轮才发现。

## 量什么

1. 画布尺寸与 dpi（由像素宽 + 假定物理宽度反推）
2. 页面背景色（四角众数）
3. 主色板（精确色众数 + 小容差贪心合并，按面积排序）
4. 轴框矩形（长直线检测）
5. 面板几何（非背景连通域外接框）
6. 文字：字形块 → 合并成行 → 行高分档 → 字号候选
7. 色带：**按行覆盖统计**（不是连通域外接框，见下）
8. 位图区（高熵块）

用法：
    python inspect_ref.py REF.png
    python inspect_ref.py REF.png --width-in 13.238 --out profile.measured.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import figkit as K                                            # noqa: E402


# ==========================================================================
# 基础
# ==========================================================================

def load(path):
    from PIL import Image
    im = Image.open(path)
    return np.asarray(im.convert("RGB")).astype(np.int16), im.size


def page_bg(a, n=40):
    """页面背景色 = 四个角点区域各自的众数。

    取众数而不是均值：参考图常被压缩过，边角有零星杂点；众数对少数杂点免疫。
    四个角分别取，可以同时发现"页面不是纯色"（有底色带盖到角落、或图被裁过）。
    """
    h, w = a.shape[:2]
    corners = {}
    for name, sl in (("tl", (slice(0, n), slice(0, n))),
                     ("tr", (slice(0, n), slice(w - n, w))),
                     ("bl", (slice(h - n, h), slice(0, n))),
                     ("br", (slice(h - n, h), slice(w - n, w)))):
        sub = a[sl[0], sl[1]].reshape(-1, 3)
        cols, cnts = np.unique(sub, axis=0, return_counts=True)
        corners[name] = [int(v) for v in cols[cnts.argmax()]]
    vals = np.array(list(corners.values()))
    uniform = bool((vals.max(axis=0) - vals.min(axis=0)).max() <= 2)
    return dict(color=corners["tl"], corners=corners, uniform=uniform)


# ==========================================================================
# 色板
# ==========================================================================

def palette(a, bg, top=14, tol=3, min_px=3000):
    """主色板：先取精确色的众数，再把相近色贪心合并。

    两个坑都踩过：

    - **不要用 `c//4*4` 量化**：(253,245,240) 会被量化成 (252,244,240)，
      后面按这个色去取样会差 1~2，验收时误判成"颜色不一致"。
      正确做法是保留精确色，量化只用于**合并判据**。
    - **不要按面积直接取前 N**：同一块色被抗锯齿/重采样打散成十几个
      几乎相同的变体，会把真正不同的色挤出榜单。必须先合并。
    - **合并容差必须小（tol<=3）**：Q3 的两条色带 (244,246,247) 与
      (240,248,248) 最大分量差仅 4，tol=8 会把它们并成一条，
      于是"3 条带"变成"2 条带"，build 少画一条还没人发现。
    """
    flat = a.reshape(-1, 3)
    cols, cnts = np.unique(flat, axis=0, return_counts=True)
    order = np.argsort(cnts)[::-1]
    bgv = np.array(bg, dtype=int)

    kept = []
    for i in order:
        n = int(cnts[i])
        if n < min_px // 4:
            break
        c = cols[i].astype(int)
        if np.abs(c - bgv).max() <= tol:
            continue
        hit = None
        for k in kept:
            if np.abs(c - np.array(k["rgb"])).max() <= tol:
                hit = k
                break
        if hit is None:
            kept.append(dict(rgb=[int(v) for v in c], px=n))
        else:
            hit["px"] += n
    kept.sort(key=lambda r: -r["px"])
    out = []
    for k in kept:
        if k["px"] < min_px:
            continue
        out.append(dict(rgb=k["rgb"], px=int(k["px"]),
                        frac=round(k["px"] / (a.shape[0] * a.shape[1]), 5)))
        if len(out) >= top:
            break
    return out


# ==========================================================================
# 轴框与面板
# ==========================================================================

def dark_mask(a, thr=110):
    return a.max(axis=2) < thr


def frame_rect(a, thr=110, min_frac=0.45):
    """最大轴框矩形：某行暗像素数超过画宽的 min_frac 即为水平长线，列同理。

    参考图里除轴框外没有这么长的直线，所以判据很稳。但**多面板图**会得到
    远多于 4 条线（Q3 实测 18 行 / 18 列，因为底色带边界也被算了进去），
    此时 `frame` 只表示"最外框"，内部网格要靠 panels 判断。
    """
    d = dark_mask(a, thr)
    h, w = d.shape
    rows = np.nonzero(d.sum(axis=1) > w * min_frac)[0]
    cols = np.nonzero(d.sum(axis=0) > h * min_frac)[0]
    if not len(rows) or not len(cols):
        return None
    # 线宽：在一条长线内部取连续暗段长度。
    # 这是轴框最容易差 1px 的地方（R3 实测参考 8px、复刻 7px），
    # 且 1px 的线宽差会在全图上产生 2~3% 的 >128 极差像素 —— 影响远大于
    # 它"看起来"的程度，所以必须单独量出来而不是靠整体 MAD 兜底。
    def _run_len(mask1d, centre):
        if not mask1d[centre]:
            return 0
        a = centre
        while a > 0 and mask1d[a - 1]:
            a -= 1
        b = centre
        while b < len(mask1d) - 1 and mask1d[b + 1]:
            b += 1
        return int(b - a + 1)

    # 取"两条相邻长线之间的中点"作为扫描位置，**不能**取暗像素最多的行：
    # 暗像素最多的行恰好是一条横轴线，沿该行扫描会一路跨到对面轴线，
    # 量出的是面板宽（R3 实测量成 3431px）而不是线宽。
    def _between(lines):
        if len(lines) < 2:
            return int(lines[0]) if len(lines) else 0
        best, bestgap = None, -1
        for k in range(len(lines) - 1):
            gap = int(lines[k + 1]) - int(lines[k])
            if gap > bestgap:
                bestgap, best = gap, (int(lines[k]) + int(lines[k + 1])) // 2
        return best

    y_scan = _between(rows)
    x_scan = _between(cols)
    # 竖线的"宽度"沿**行**方向量（横切竖线）；横线的"厚度"沿**列**方向量。
    vline = _run_len(d[y_scan, :], int(cols[0]))
    hline = _run_len(d[:, x_scan], int(rows[0]))
    return dict(left=int(cols.min()), top=int(rows.min()),
                right=int(cols.max()), bottom=int(rows.max()),
                n_row_lines=int(len(rows)), n_col_lines=int(len(cols)),
                vline_w=vline, hline_w=hline)


def find_panels(a, bg, min_frac=0.02):
    """面板几何：非背景连通域的外接框。

    用"非背景"而不是"轴框"：多面板图里每块面板的轴框是独立的，
    而"非背景"能把曲线+色带+轴框一起圈进去，更接近人眼看到的"面板"。

    ## 阈值必须是**相对**的，不能用页面积的绝对值

    早期用 `size >= page_area * 0.02`（页面积的 2%）。这在线条图上必崩：
    线条图的墨迹总量可能只有 1~2%，**最大的连通域就是面板本身**，
    它永远达不到"页面积的 2%"。

    实测三张图的最大连通域占页面积：

        对照图(easy)  2.222%   ← 侥幸过线（阈值 2%，余量只有 0.2%）
        双轴图(mesh)  1.010%   ← **被过滤，panels 变成空列表**
        P5 复杂图    18.214%   ← 因为有大量色带填充

    也就是说这个阈值一直处在"碰巧能用"的状态，遇到稀疏的线条图就失效。

    新判据：**相对于最大连通域**取比例（默认 10%），并保留一个很低的
    绝对下限（防止把标点符号当成面板）。这样线条图和满色带图都能过。
    """
    from scipy import ndimage
    m = np.abs(a - np.array(bg)).max(axis=2) > 8
    m = ndimage.binary_closing(m, structure=np.ones((9, 9)))
    lbl, n = ndimage.label(m)
    if n == 0:
        return []
    sizes = ndimage.sum(m, lbl, range(1, n + 1))
    biggest = float(sizes.max()) if len(sizes) else 0.0
    # 相对判据（10% of 最大连通域）+ 极低绝对下限（页面积 0.05%）
    thresh = max(biggest * min_frac * 5.0, m.size * 0.0005)
    out = []
    for i, sz in enumerate(sizes, start=1):
        if sz < thresh:
            continue
        ys, xs = np.nonzero(lbl == i)
        out.append(dict(left=int(xs.min()), top=int(ys.min()),
                        right=int(xs.max()), bottom=int(ys.max()),
                        px=int(sz),
                        w=int(xs.max() - xs.min() + 1),
                        h=int(ys.max() - ys.min() + 1)))
    out.sort(key=lambda r: (r["top"], r["left"]))
    return out


# ==========================================================================
# 文字
# ==========================================================================

def text_boxes(a, thr=110, min_h=8, max_h=None,
               min_solidity=0.22, max_ratio=24.0, exclude=None):
    """字形块：暗色连通域，过滤掉曲线碎片。

    为什么需要 solidity 过滤：一条曲线的连通域外接框很高（可能 3000px），
    但框内填充率只有 1~3%；真正的字块填充率通常 25% 以上。
    不做这一步时 Q3 的"字号档位"会量出 16 档——大部分是曲线分段。
    """
    from scipy import ndimage
    d = dark_mask(a, thr)
    # 照片内部的暗连通域会被当成"文字"（Q3 实测多出 283 个假候选），
    # 必须把已识别的位图区先抹掉。
    for r in (exclude or []):
        d[max(0, r["top"]):r["bottom"] + 1,
          max(0, r["left"]):r["right"] + 1] = False
    lbl, n = ndimage.label(d)
    if n == 0:
        return []
    out = []
    for i, sl in enumerate(ndimage.find_objects(lbl), start=1):
        if sl is None:
            continue
        h = sl[0].stop - sl[0].start
        w = sl[1].stop - sl[1].start
        if h < min_h or (max_h and h > max_h) or w < 2:
            continue
        if w / float(h) > max_ratio:
            continue                     # 太扁 → 是线，不是字
        area = int((lbl[sl] == i).sum())
        sol = area / float(h * w)
        if sol < min_solidity:
            continue                     # 填充率太低 → 曲线/斜线
        out.append(dict(left=int(sl[1].start), top=int(sl[0].start),
                        right=int(sl[1].stop - 1),
                        bottom=int(sl[0].stop - 1),
                        h=int(h), w=int(w), solidity=round(sol, 3)))
    return out


def text_lines(a, exclude=None, thr=110, max_h_frac=0.05, gap=18):
    """把单字块合并成**文本行**，返回行的 bbox 与墨迹高。

    单字块高度受字形影响极大（"o" 与 "j" 差一倍，"(" 与 "1" 也差一半），
    直接对字块分档会得到一堆噪声档位（Q3 实测 11 档，其中 6 档同字号）。
    合并成行后行高 = 这一行最高的字，才真正对应字号。
    """
    from scipy import ndimage
    H = a.shape[0]
    d = dark_mask(a, thr)
    for r in (exclude or []):
        d[max(0, r["top"]):r["bottom"] + 1,
          max(0, r["left"]):r["right"] + 1] = False
    # 水平膨胀把同一行相邻字粘起来；纵向只用 3px 避免跨行
    m = ndimage.binary_dilation(d, structure=np.ones((3, gap)))
    lbl, n = ndimage.label(m)
    if n == 0:
        return []
    out = []
    for i, sl in enumerate(ndimage.find_objects(lbl), start=1):
        if sl is None:
            continue
        sub = d[sl] & (lbl[sl] == i)
        if not sub.any():
            continue
        ys, xs = np.nonzero(sub)
        h = int(ys.max() - ys.min() + 1)
        w = int(xs.max() - xs.min() + 1)
        if h > H * max_h_frac or w < 6 or h < 5:
            continue
        out.append(dict(left=int(xs.min() + sl[1].start),
                        top=int(ys.min() + sl[0].start),
                        right=int(xs.max() + sl[1].start),
                        bottom=int(ys.max() + sl[0].start),
                        h=h, w=w,
                        fill=round(float(sub.sum()) / (h * w), 3)))
    out.sort(key=lambda r: (r["top"], r["left"]))
    return out


def text_size_bands(boxes, merge=3):
    """按行高分档（同字号的行高相差 ≤ merge px）。"""
    if not boxes:
        return []
    hs = sorted(b["h"] for b in boxes)
    bands, cur = [], [hs[0]]
    for h in hs[1:]:
        if h - cur[-1] <= merge:
            cur.append(h)
        else:
            bands.append(cur); cur = [h]
    bands.append(cur)
    out = []
    for b in bands:
        lo, hi = b[0], b[-1]
        members = [x for x in boxes if lo <= x["h"] <= hi]
        out.append(dict(h_lo=lo, h_hi=hi, h=int(np.median(b)), n=len(members),
                        boxes=members[:40]))
    out.sort(key=lambda r: -r["n"])
    return out


# ==========================================================================
# 字号反推：**不可唯一确定**，只能给候选
# ==========================================================================

def fs_table(env, fss=(6, 7, 8, 9, 9.5, 10, 10.5, 11, 12, 13, 14, 15, 16, 18, 20, 24)):
    """本机字体在各字号下的墨迹高，分"全高"（含上下伸部）与"x 高"两类。

    为什么要分两类：行高 = 该行**最高那个字**的墨迹高。"Hg" 有升部+降部，
    "ace" 只有 x 高，16pt 的 "ace"（64px）与 8pt 的 "Hg"（59px）几乎一样高。
    所以"行高 64px"对应哪个字号，**脱离内容就无法判定**。
    """
    out = dict(full=[], xh=[])
    for fs in fss:
        out["full"].append([fs, int(K.ink("Hg", fs, env).h)])
        out["xh"].append([fs, int(K.ink("ace", fs, env).h)])
    out["note"] = ("full=含上下伸部的行（有 p/g/y/q/j 或大写字母开头即可）；"
                   "xh=纯 x 高行（如 'ace'）。两者相差约 0.55 倍，"
                   "只看行高无法区分字号，必须结合行内字符。")
    return out


def fs_from_height(h, table, kind="full"):
    pts = table[kind]
    if h <= pts[0][1]:
        return pts[0][0]
    if h >= pts[-1][1]:
        return pts[-1][0]
    for i in range(len(pts) - 1):
        h0, h1 = pts[i][1], pts[i + 1][1]
        if h0 <= h <= h1:
            t = (h - h0) / float(h1 - h0) if h1 > h0 else 0.0
            return round(pts[i][0] + t * (pts[i + 1][0] - pts[i][0]), 1)
    return None


def annotate_bands(bands, ftab):
    """给每档行高挂上"可能的字号"，两种字形类各给一个。"""
    if not ftab:
        return bands
    for b in bands:
        b["fs_if_full"] = fs_from_height(b["h"], ftab, "full")
        b["fs_if_xheight"] = fs_from_height(b["h"], ftab, "xh")
        long_lines = [x for x in b["boxes"] if x["w"] >= 6 * b["h"] * 0.35]
        b["likely"] = ("full" if len(long_lines) >= max(1, b["n"] // 2)
                       else "ambiguous")
    return bands


# ==========================================================================
# 色带：按行覆盖，不用连通域
# ==========================================================================

def band_regions(a, bg, pal, cover_frac=0.35, min_rows=20):
    """色带：对每个主色，求它**在哪些行上覆盖了足够宽的横向区域**。

    为什么不用连通域外接框：色带会被曲线、图例、照片切开，同一块色会碎成
    好几个连通域（Q3 实测 3 条带碎成 14 块），外接框就完全对不上。
    人眼看色带看的是"这一段行整体是这个色"，所以正确量法是**按行统计**：
    某一行里这个色占宽度 > cover_frac，这一行就属于该色带。

    返回 [{rgb, y_runs:[[y0,y1],...], x_lo, x_hi, px}]，`y_runs` 是连续行段，
    这才是可以直接写进 build 的东西（"y 从 1.30 到 2.60 涂这个色"）。
    """
    from scipy import ndimage
    H, W = a.shape[:2]
    out = []
    for p in pal:
        m = K.color_mask(a, p["rgb"], tol=2)
        if m.sum() < H * W * 0.005:
            continue
        rowcov = m.sum(axis=1) / float(W)
        on = rowcov > cover_frac
        if on.sum() < min_rows:
            continue
        runs, y = [], None
        for i in range(H):
            if on[i] and y is None:
                y = i
            elif not on[i] and y is not None:
                if i - y >= min_rows:
                    runs.append([y, i - 1])
                y = None
        if y is not None and H - y >= min_rows:
            runs.append([y, H - 1])
        if not runs:
            continue
        # x 范围取**参与行段内部的逐行中位数**，不要取全图极值：
        # 参考图里轴标题文字的抗锯齿边缘会偶然命中该色（Q3 实测把
        # x_lo 从 398 拉到 66），取极值会让整个色带判定失败。
        inner = [r for r in runs]
        # x 范围：取**最大连通域**的 bbox。
        #
        # 试过的四种都失败（记录在此以免重犯）：
        #   全图极值   → 轴标题抗锯齿边缘偶然命中该色（Q3 把 x_lo 从 398 拉到 66）
        #   逐行中位数 → 随取样行跳动（R3 同一色带 545 / 472 不等）
        #   众数       → 更差（R3 取到 739）
        #   分位数     → p5 取到 219，也不稳
        # 根因：色带左缘本身是渐晕软边，单个统计量无法代表。
        # 而"最大连通域"在两幅图里都是同一样东西（色带主体），把碎块
        # （曲线切口、文字边缘）自然排除掉，是唯一稳定的定义。
        # 先**开运算**去掉散点：轴标题的抗锯齿边缘会偶然命中该色，
        # 数量极小（Q3 实测 69 个，x 全 <200）却恰好与色带主体相隔 1~2px
        # 因而连通，把 bbox 一路拉到 x=66。
        # 3×3 开运算正好抹掉这类 1~2px 宽的触须，不影响色带本体。
        # 1) 开运算去散点（轴标题抗锯齿边缘：Q3 实测 69 个，x 全 <200，
        #    却恰好与色带主体相隔 1~2px 因而连通，把 bbox 拉到 x=66）
        m_clean = ndimage.binary_opening(m, structure=np.ones((5, 5)))
        if m_clean.sum() < m.sum() * 0.5:
            m_clean = m
        # 2) **只保留落在行段内的块**：色带被曲线切成好几块
        #    （Q3 实测最大块只有 x[5269,7877]），取单块必然偏。
        #    正确做法：把所有与色带行段有交集的块的外接框并起来。
        m_rows = np.zeros_like(m_clean)
        for (ra, rb) in runs:
            m_rows[ra:rb + 1] = m_clean[ra:rb + 1]
        lbl, ncc = ndimage.label(m_rows)
        if ncc:
            sizes = ndimage.sum(m_rows, lbl, range(1, ncc + 1))
            keep = [i + 1 for i, sz in enumerate(sizes)
                    if sz >= m_rows.size * 0.0002]
            if not keep:
                keep = [int(sizes.argmax()) + 1]
            sel_mask = np.isin(lbl, keep)
            ys_m, xs_m = np.nonzero(sel_mask)
            x_lo, x_hi = int(xs_m.min()), int(xs_m.max())
        else:
            x_lo = x_hi = 0
        x_ref_row = int(np.argmax(rowcov))
        out.append(dict(rgb=p["rgb"], px=int(m.sum()),
                        y_runs=runs,
                        x_lo=x_lo, x_hi=x_hi, x_ref_row=x_ref_row,
                        row_cover=round(float(rowcov.max()), 3)))
    out.sort(key=lambda r: -r["px"])
    return out


# ==========================================================================
# 位图区
# ==========================================================================

def entropy_blocks(a, block=64, min_colors=120, min_blocks=2):
    """位图插图区：块内颜色种类数极高的块。

    用**绝对阈值**（每块 >120 种色）而不是"相对最大值"：相对阈值会在没有
    照片的图上把最杂的色带边缘误判成照片。64×64 的纯色/渐变块颜色数 <20；
    真实照片块通常 >400。R3 实测正好找到 10 个缩略图区，与案例记录一致。
    """
    from scipy import ndimage
    h, w = a.shape[:2]
    ny, nx = h // block, w // block
    if ny < 2 or nx < 2:
        return []
    sub = a[:ny * block, :nx * block].reshape(ny, block, nx, block, 3)
    sub = sub.transpose(0, 2, 1, 3, 4).reshape(ny, nx, block * block, 3)
    q = sub // 8
    uniq = np.zeros((ny, nx), int)
    for j in range(ny):
        for i in range(nx):
            uniq[j, i] = len(np.unique(q[j, i].reshape(-1, 3), axis=0))
    m = uniq > min_colors
    if m.sum() < min_blocks:
        return []
    lbl, n = ndimage.label(ndimage.binary_closing(m, np.ones((3, 3))))
    out = []
    for i in range(1, n + 1):
        ys, xs = np.nonzero(lbl == i)
        if len(ys) < min_blocks:
            continue
        out.append(dict(left=int(xs.min() * block), top=int(ys.min() * block),
                        right=int((xs.max() + 1) * block - 1),
                        bottom=int((ys.max() + 1) * block - 1),
                        blocks=int(len(ys)),
                        w=int((xs.max() - xs.min() + 1) * block),
                        h=int((ys.max() - ys.min() + 1) * block)))
    out.sort(key=lambda r: -r["blocks"])
    return out


# ==========================================================================
# 汇总
# ==========================================================================

def inspect(path, dpi=600.0, width_in=None, env=None):
    a, size = load(path)
    H, W = a.shape[:2]
    bg = page_bg(a)
    pal = palette(a, bg["color"])
    fr = frame_rect(a)
    panels = find_panels(a, bg["color"])
    ent = entropy_blocks(a)
    tb = text_boxes(a, max_h=int(H * 0.05), exclude=ent)
    tl = text_lines(a, exclude=ent)
    bands = band_regions(a, bg["color"], pal)
    ftab = fs_table(env) if env is not None else None

    if width_in is None:
        width_in = W / dpi
        assumed_phys = True
    else:
        dpi = W / width_in
        assumed_phys = False
    height_in = H / dpi

    return dict(
        source=os.path.abspath(path),
        generated_at=__import__("time").strftime("%Y-%m-%dT%H:%M:%S"),
        canvas=dict(w_px=W, h_px=H, dpi=round(dpi, 3),
                    w_in=round(width_in, 4), h_in=round(height_in, 4),
                    assumed_physical=assumed_phys),
        background=bg,
        palette=pal,
        frame=fr,
        panels=panels,
        text=dict(
            n_glyphs=len(tb),
            n_lines=len(tl),
            size_bands=annotate_bands(text_size_bands(tl, merge=3), ftab),
            lines=tl[:200],
            fs_table=ftab,
        ),
        band_regions=bands,
        image_regions=ent,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ref")
    ap.add_argument("--dpi", type=float, default=0.0,
                    help="已知 dpi（0 = 由 --width-in 反推，都没给则按 600）")
    ap.add_argument("--width-in", type=float, default=None)
    ap.add_argument("--out", default="")
    a = ap.parse_args()

    if not os.path.isfile(a.ref):
        print("找不到参考图: %s" % a.ref)
        return 2
    try:
        env = K.Env()
    except Exception as e:                                    # noqa: BLE001
        print("!! 读不到 env.json（%s），字号候选将被跳过。" % e)
        env = None
    prof = inspect(a.ref, dpi=a.dpi or 600.0,
                   width_in=a.width_in, env=env)

    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.ref)),
                                "profile.measured.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(prof, f, indent=1, ensure_ascii=False)

    c = prof["canvas"]
    print("画布 %d x %d px  (%.3f x %.3f in @ %.1f dpi)"
          % (c["w_px"], c["h_px"], c["w_in"], c["h_in"], c["dpi"]))
    print("背景 %s  均匀=%s" % (prof["background"]["color"],
                               prof["background"]["uniform"]))
    print("主色 %d 个：" % len(prof["palette"]))
    for p in prof["palette"][:10]:
        print("   %-18s %6.2f%%" % (str(tuple(p["rgb"])), 100 * p["frac"]))
    if prof["frame"]:
        f = prof["frame"]
        print("轴框 L/T/R/B = %d/%d/%d/%d（%d 行线 %d 列线）"
              % (f["left"], f["top"], f["right"], f["bottom"],
                 f["n_row_lines"], f["n_col_lines"]))
    print("面板 %d 个" % len(prof["panels"]))
    for p in prof["panels"][:10]:
        print("   x[%d,%d] y[%d,%d]  %dx%d"
              % (p["left"], p["right"], p["top"], p["bottom"], p["w"], p["h"]))
    tb_ = prof["text"]
    print("文字行 %d 条（%d 个字形块），%d 档行高：%s"
          % (tb_["n_lines"], tb_["n_glyphs"], len(tb_["size_bands"]),
             [(b["h"], b["n"]) for b in tb_["size_bands"][:8]]))
    for b in tb_["size_bands"][:6]:
        print("   h=%3d n=%3d  fs_full=%-5s fs_xh=%-5s %s"
              % (b["h"], b["n"], b.get("fs_if_full"), b.get("fs_if_xheight"),
                 b.get("likely")))
    print("色带 %d 个（按行覆盖）：" % len(prof["band_regions"]))
    for b in prof["band_regions"]:
        print("   %-18s y_runs=%s x[%d,%d] cover=%.2f"
              % (str(tuple(b["rgb"])), b["y_runs"], b["x_lo"], b["x_hi"],
                 b["row_cover"]))
    print("位图区 %d 个" % len(prof["image_regions"]))
    for r in prof["image_regions"][:10]:
        print("   x[%d,%d] y[%d,%d] %dx%d"
              % (r["left"], r["right"], r["top"], r["bottom"], r["w"], r["h"]))
    print("\n写入 %s" % out)
    print("提醒：palette 的**用途**（曲线/色带/文字）程序判不出来，"
          "需要补到 profile.json 的 assumed 段。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
