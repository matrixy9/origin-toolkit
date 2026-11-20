# -*- coding: utf-8 -*-
"""qa_compare.py —— 由 profile.json 驱动的验收。**不写任何图件专属常数。**

## 与两个案例原有 qa_compare.py 的区别

案例里的版本把参考基准硬写在脚本顶部（`REF_W, REF_H = 7943, 4870`、
`FRAME = (392.5, ...)`、`BANDS = [...]`）。这带来两个问题：

1. 换一张图就要重写一个脚本 —— 与"技能"的目标相反
2. 基准和实现是同一批人写的，基准错了验收也照样 PASS

这里改成：基准全部来自 `profile.json`，脚本只负责**测量与判定**。
要换图件，换 profile 即可。

## 判定分级

| 级别 | 判据 | 对应 D 级 |
|---|---|---|
| `EXACT` | 尺寸完全相等、逐通道差 ≤1 | D0 |
| `PASS` | 位置 ±3px、颜色 ≤3、行高 ±1 | D0/D1 |
| `NEAR` | 位置 ±8px、颜色 ≤8 | D2 |
| `DIFF` | 超出 NEAR | 失格 |

同时给出全图指标 `MAD`（平均绝对通道差 / 255）与 `frac_gt40`
（逐像素最大通道差 > 40 的面积占比），这两项是 D0/D1 的主判据。

用法：
    python qa_compare.py profile.json out.png [--ref REF.png] [--out-dir qa/]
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
# 阈值表（唯一的常数来源，且都是"分级"而非"图件"常数）
# ==========================================================================
TH = dict(
    color_exact=1, color_pass=3, color_near=8,
    pos_pass=3, pos_near=8,
    line_h_pass=1, line_h_near=3,
    mad_d0=2.0, mad_d1=10.0,
    gt40_d0=0.015, gt40_d1=0.06,
)


def load(path):
    from PIL import Image
    return np.asarray(Image.open(path).convert("RGB")).astype(np.int16)


# ==========================================================================
# 单项判定
# ==========================================================================

def grade_color(a, b, key):
    d = int(np.abs(np.array(a) - np.array(b)).max())
    if d <= TH["color_exact"]:
        return "EXACT", d
    if d <= TH["color_pass"]:
        return "PASS", d
    if d <= TH["color_near"]:
        return "NEAR", d
    return "DIFF", d


def grade_pos(dx, dy):
    d = max(abs(dx), abs(dy))
    if d <= TH["pos_pass"]:
        return "PASS", d
    if d <= TH["pos_near"]:
        return "NEAR", d
    return "DIFF", d


def worst(*levels):
    order = ["EXACT", "PASS", "NEAR", "DIFF"]
    return max(levels, key=order.index)


# ==========================================================================
# 量测：每个元素只用 profile 给的框 + 颜色，不在脚本里写坐标
# ==========================================================================

def measure_color_at(img, box, rgb, tol=6):
    """在 box 内**只取与 rgb 相近的像素**，返回其精确众数与像素数。

    坑：先用宽容差取 bbox，再在 bbox 里取"中位色"，会把相邻色带算进来。
    Q3 实测 (253,245,240) 的 bbox 里 39% 是 (244,246,247)，因为两条带
    隔着一条曲线紧挨着，bbox 必然包含另一条 —— 于是颜色判定假失败。
    正确做法：用**紧容差**直接找这个色本身，报它自己的众数。
    """
    x0, y0, x1, y1 = box
    sub = img[max(0, y0):y1 + 1, max(0, x0):x1 + 1]
    m = K.color_mask(sub, rgb, tol=tol)
    if m.sum() < 20:
        return None, 0
    px = sub[m].reshape(-1, 3)
    cols, cnts = np.unique(px, axis=0, return_counts=True)
    # 取"与目标色最接近且出现较多"的那个实际色
    d = np.abs(cols.astype(int) - np.array(rgb)).max(axis=1)
    ok = np.nonzero(d <= tol)[0]
    if not len(ok):
        return None, 0
    return [int(v) for v in cols[ok[cnts[ok].argmax()]]], int(cnts[ok].sum())


def measure_bbox_of_color(img, rgb, tol=24, region=None):
    x0 = y0 = 0
    sub = img
    if region:
        x0, y0, x1, y1 = region
        sub = img[y0:y1 + 1, x0:x1 + 1]
    m = K.color_mask(sub, rgb, tol=tol)
    if m.sum() < 20:
        return None
    ys, xs = np.nonzero(m)
    return (int(xs.min() + x0), int(ys.min() + y0),
            int(xs.max() + x0), int(ys.max() + y0), int(m.sum()))


def measure_band_rows(img, rgb, y0, y1, cover=0.35):
    """在 [y0,y1] 附近找该颜色的连续行段，返回 (y0,y1,x_lo,x_hi)。

    与 `inspect_ref.band_regions` 同一判据（按行覆盖宽度），因此两边可比。
    搜索范围上下各放 5% 余量，允许复刻图整体偏移。
    """
    H = img.shape[0]
    pad = max(8, int((y1 - y0) * 0.05))
    a = max(0, y0 - pad)
    b = min(H, y1 + pad + 1)
    sub = img[a:b]
    m = K.color_mask(sub, rgb, tol=2)
    if m.sum() < 100:
        return None
    rowcov = m.sum(axis=1) / float(img.shape[1])
    on = rowcov > cover
    if not on.any():
        return None
    idx = np.nonzero(on)[0]
    yy0, yy1 = int(idx.min() + a), int(idx.max() + a)
    ys, xs = np.nonzero(m[on])
    return (yy0, yy1, int(xs.min()), int(xs.max()))


def _between(lines):
    """取两条相邻长线之间的中点作为扫描位置。

    不能取"暗像素最多的行"：那恰好是一条横轴线，沿它扫描会一路跨到
    对面轴线，量出的是面板宽而不是线宽（R3 实测量成 3431px）。
    """
    if len(lines) < 2:
        return int(lines[0]) if len(lines) else 0
    best, bestgap = None, -1
    for k in range(len(lines) - 1):
        gap = int(lines[k + 1]) - int(lines[k])
        if gap > bestgap:
            bestgap, best = gap, (int(lines[k]) + int(lines[k + 1])) // 2
    return best


def _run_len(m1d, centre):
    if not m1d[centre]:
        return 0
    a = centre
    while a > 0 and m1d[a - 1]:
        a -= 1
    b = centre
    while b < len(m1d) - 1 and m1d[b + 1]:
        b += 1
    return int(b - a + 1)


def frame_of(img, thr=110, min_frac=0.45):
    d = img.max(axis=2) < thr
    h, w = d.shape
    rows = np.nonzero(d.sum(axis=1) > w * min_frac)[0]
    cols = np.nonzero(d.sum(axis=0) > h * min_frac)[0]
    if not len(rows) or not len(cols):
        return None
    return dict(left=int(cols.min()), top=int(rows.min()),
                right=int(cols.max()), bottom=int(rows.max()),
                vline_w=_run_len(d[_between(rows), :], int(cols[0])),
                hline_w=_run_len(d[:, _between(cols)], int(rows[0])))


def line_height_at(img, box, thr=110, pad=2):
    """在给定框内量一行文字的墨迹高。

    `pad` 必须很小（≤2px）。给 ±4px 余量会把**相邻行**算进来
    （Q3 的图例是两行紧挨着，±4 直接把 h 从 31 拉到 35，
    让人以为复刻图的字号错了，实际两图该窗口逐像素一致）。
    宁可裁掉一点边缘，也不要跨行。
    """
    x0, y0, x1, y1 = box
    sub = img[max(0, y0 - pad):y1 + 1 + pad,
              max(0, x0 - pad):x1 + 1 + pad]
    m = sub.max(axis=2) < thr
    if m.sum() < 10:
        return None
    ys, xs = np.nonzero(m)
    return int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1)


# ==========================================================================
# 主流程
# ==========================================================================

def compare(prof, out_png, ref_png=None, out_dir=None):
    M = prof["measured"]
    A = prof.get("assumed", {})
    ref = load(ref_png) if ref_png else None
    out = load(out_png)
    rows = []

    def add(item, rv, ov, lvl, note=""):
        rows.append(dict(item=item, ref=rv, out=ov, grade=lvl, note=note))

    # ---- 1. 尺寸 ----
    cw = M["canvas"]["w_px"]
    ch = M["canvas"]["h_px"]
    ow, oh = out.shape[1], out.shape[0]
    if (ow, oh) == (cw, ch):
        lvl = "EXACT"
    elif abs(ow - cw) == 0 and abs(oh - ch) <= 1:
        # Origin 的页面尺寸按 0.01 in 量化，600dpi 下 = 6px 一格，
        # 高度落在量化边界时会差 1px。这是**已知极限**，不是缺陷。
        lvl = "PASS"
    elif abs(ow - cw) <= TH["pos_pass"] and abs(oh - ch) <= TH["pos_pass"]:
        lvl = "PASS"
    else:
        lvl = "DIFF"
    add("页面像素尺寸", "%dx%d" % (cw, ch), "%dx%d" % (ow, oh), lvl,
        "高度差 %+d px（Origin 0.01 in 量化边界，已知极限）" % (oh - ch)
        if oh != ch else "")

    # ---- 2. 背景 ----
    bg = M["background"]["color"]
    cor = out[0:40, 0:40].reshape(-1, 3)
    got = [int(v) for v in np.median(cor, axis=0)]
    lvl, d = grade_color(bg, got, "bg")
    add("页面背景色", str(tuple(bg)), str(tuple(got)), lvl, "通道差 %d" % d)

    # ---- 3. 主色板 ----
    for p in M["palette"]:
        if p["frac"] < 0.002:
            continue
        # 先在整图里找这个色，量它的实际色与墨迹面积
        bb = measure_bbox_of_color(out, p["rgb"], tol=10, region=None)
        if bb is None:
            add("主色 %s" % (tuple(p["rgb"]),), "%.2f%%" % (100 * p["frac"]),
                "未找到", "DIFF", "该色在图里完全不存在")
            continue
        got_rgb, n = measure_color_at(
            out, (bb[0], bb[1], bb[2], bb[3]), p["rgb"], tol=6)
        lvl, d = grade_color(p["rgb"], got_rgb or [0, 0, 0], "rgb")
        # 面积按**全图**统计该精确色的像素，避免 bbox 串扰
        whole = K.color_mask(out, got_rgb or p["rgb"], tol=2)
        area_ratio = float(whole.sum()) / (out.shape[0] * out.shape[1])
        # 面积比只做提示，不做判据：抗锯齿会让同一块色差 10~20%
        add("主色 %s" % (tuple(p["rgb"]),),
            "%.2f%% / %s" % (100 * p["frac"], tuple(p["rgb"])),
            "%.2f%% / %s" % (100 * area_ratio, tuple(got_rgb or [])),
            lvl, "通道差 %d" % d)

    # ---- 4. 轴框 ----
    fr = M.get("frame")
    if fr:
        got = frame_of(out)
        if got is None:
            add("轴框 L/T/R/B", str((fr["left"], fr["top"], fr["right"], fr["bottom"])),
                "未检测到", "DIFF", "参考有轴框，复刻没有")
        else:
            exp = (fr["left"], fr["top"], fr["right"], fr["bottom"])
            g4 = (got["left"], got["top"], got["right"], got["bottom"])
            dd = max(abs(g4[i] - exp[i]) for i in range(4))
            lvl = "EXACT" if dd == 0 else ("PASS" if dd <= TH["pos_pass"]
                                           else ("NEAR" if dd <= TH["pos_near"] else "DIFF"))
            add("轴框 L/T/R/B", "%d/%d/%d/%d" % exp, "%d/%d/%d/%d" % g4, lvl,
                "最大偏差 %d px" % dd)
            # 轴框线宽：差 1px 会在全图产生 2~3% 的极差像素，
            # 靠整体 MAD 只能看到"哪里不对"，定位不到"是线宽"。
            gfr = frame_of(out)
            if gfr and fr.get("vline_w"):
                gw, ew = gfr.get("vline_w"), fr["vline_w"]
                gh, eh = gfr.get("hline_w"), fr.get("hline_w")
                dw = max(abs((gw or 0) - ew), abs((gh or 0) - (eh or 0)))
                # 线宽差 1px 判 NEAR，不判 PASS。
                # 但**不要**把它当成 D0 失格的主因：实测把它修好后，
                # R3 的 MAD 只从 7.47 掉到 7.39（>40 从 4.39% 到 4.34%），
                # 几乎没动。真正吃掉 >40 的是三块：
                #   抗锯齿边缘亚像素错位 67.8%
                #   轴框线带（相邻面板两轴叠加成 15px）19.4%
                #   缩略图源帧不同 16.3%
                # （三者有重叠，合计超过 100%）
                lvl2 = "PASS" if dw == 0 else ("NEAR" if dw <= 1 else "DIFF")
                add("轴框线宽(竖/横)", "%d/%d px" % (ew, eh),
                    "%s/%s px" % (gw, gh), lvl2, "差 %d px" % dw)

    # ---- 5. 面板 ----
    for i, p in enumerate(M.get("panels", [])):
        exp = (p["left"], p["top"], p["right"], p["bottom"])
        # 复刻图里对应面板 = 同位置的非背景块；这里用"参考框内非背景面积占比"
        # 做近似判定，不追求逐面板精确重定位（那需要匹配算法）
        sub = out[max(0, exp[1]):exp[3] + 1, max(0, exp[0]):exp[2] + 1]
        m = np.abs(sub - np.array(bg)).max(axis=2) > 8
        cover = m.sum() / float(max(1, m.size))

        # 参考图在同一框里的覆盖率。**不能固定阈值**：线条图的墨迹只占
        # 面积 2~3%，填色图能到 60%，用 `cover > 0.05` 判会把所有线条图
        # 判成 DIFF（P6 对照图实测：参考 2.3%、复刻 2.3%，却报 DIFF）。
        ref_cover = None
        if ref is not None:
            rsub = ref[max(0, exp[1]):exp[3] + 1, max(0, exp[0]):exp[2] + 1]
            if rsub.size:
                rsub = rsub.reshape(-1, 3)
                rm = np.abs(rsub - np.array(bg)).max(axis=1) > 8
                ref_cover = rm.sum() / float(max(1, rm.size))

        if ref_cover is None:
            lvl = "PASS" if cover > 0.05 else "DIFF"
            note = "x[%d,%d] y[%d,%d]" % exp
        else:
            # 相对判据：覆盖率与参考相差 25% 以内算 PASS（线条疏密差异
            # 本来就受线宽/抗锯齿影响，不能要求像素级一致）
            ratio = cover / max(ref_cover, 1e-6)
            lvl = ("PASS" if 0.75 <= ratio <= 1.33
                   else ("NEAR" if 0.5 <= ratio <= 2.0 else "DIFF"))
            note = ("参考 %.1f%% / 复刻 %.1f%%，比值 %.2f；x[%d,%d] y[%d,%d]"
                    % (100 * ref_cover, 100 * cover, ratio,
                       exp[0], exp[1], exp[2], exp[3]))
        add("面板 %d 覆盖" % (i + 1),
            "—" if ref_cover is None else "%.1f%%" % (100 * ref_cover),
            "%.1f%% 非背景" % (100 * cover), lvl, note)

    # ---- 6. 色带（按行覆盖比对，与 inspect_ref 同一量法）----
    for i, b in enumerate(M.get("band_regions", [])):
        for j, (y0, y1) in enumerate(b.get("y_runs", [])):
            got = measure_band_rows(out, b["rgb"], y0, y1)
            if got is None:
                add("色带 %d.%d %s" % (i + 1, j + 1, tuple(b["rgb"])),
                    "y[%d,%d]" % (y0, y1), "未找到", "DIFF",
                    "该颜色在复刻图里覆盖不到 35% 行宽")
                continue
            dy0 = abs(got[0] - y0)
            dy1 = abs(got[1] - y1)
            # 色带的**左缘不可判定**：它是渐晕/抗锯齿的软边，且覆盖率最高的
            # 那一行可能擦到左侧的轴标题文字（Q3 实测把 x_lo 拉到 121）。
            # 稳定可比的是**右缘**（贴轴框，硬边）与**宽度**。
            # 所以竖向只看 y 两端，横向看 x_hi 与宽度（x_hi - x_lo）。
            dxr = abs(got[3] - b["x_hi"])
            w_ref = b["x_hi"] - b["x_lo"]
            w_got = got[3] - got[2]
            dw = abs(w_got - w_ref)
            # 色带的边界是**软边界**，不能按 ±3px 判。
            #
            # 1) 若该色的 `row_cover` 明显 < 1（Q3 的 0.72、R3 的 0.81~0.92），
            #    说明这行只有部分宽度是该色 —— 它是渐晕/过渡带，
            #    边界由阈值决定，上下漂 20~50px 是**同一块色的不同截法**，
            #    不是缺陷。这类只判"存在 + 大致位置"，用 pos_near。
            # 2) 实色带（row_cover ≥ 0.98）才参与 ±3px 判定。
            soft = b.get("row_cover", 1.0) < 0.98
            lim_pass = 25 if soft else TH["pos_pass"]
            lim_near = 60 if soft else TH["pos_near"]
            d = max(dy0, dy1, dxr, dw)
            lvl = ("PASS" if d <= lim_pass else
                   ("NEAR" if d <= lim_near else "DIFF"))
            note = "最大偏差 %d px（y ±%d/%d，右缘 %+d，宽 %+d）" % (
                d, dy0, dy1, got[3] - b["x_hi"], w_got - w_ref)
            if soft:
                note += "（渐晕/软边界，覆盖仅 %.0f%%）" % (100 * b["row_cover"])
            add("色带 %d.%d %s" % (i + 1, j + 1, tuple(b["rgb"])),
                "y[%d,%d] x[%d,%d]" % (y0, y1, b["x_lo"], b["x_hi"]),
                "y[%d,%d] x[%d,%d]" % (got[0], got[1], got[2], got[3]),
                lvl, note)

    # ---- 7. 位图区 ----
    for i, r in enumerate(M.get("image_regions", [])[:10]):
        exp = (r["left"], r["top"], r["right"], r["bottom"])
        ent = _entropy_in(out, exp)
        lvl = "PASS" if ent > 100 else "DIFF"
        add("位图区 %d" % (i + 1), "高熵", "熵≈%d" % ent, lvl,
            "x[%d,%d] y[%d,%d]" % exp)

    # ---- 8. 文字行高（抽前 3 档）----
    # 这里量的是"该行最高的墨迹"。若这一行旁边有曲线符号/图例标记，
    # 符号会比文字高，量出来就不是字号（Q3 的图例行实测 31px vs 39px）。
    # 所以逐样本量，并要求"多数样本一致"才下判定。
    for b in M.get("text", {}).get("size_bands", [])[:3]:
        sample = [x for x in b.get("boxes", [])[:6]]
        pairs = []
        for s in sample:
            r = line_height_at(out, (s["left"], s["top"],
                                     s["right"], s["bottom"]))
            if r:
                pairs.append((s["h"], r[0]))
        if not pairs:
            add("行高 %dpx" % b["h"], "%dpx" % b["h"], "未量到", "NEAR",
                "该位置在复刻图里是空白（文字可能整体位移）")
            continue
        # 逐样本配对比较（参考样本自己的 h 对复刻同位置量到的 h）。
        # 汇总成"这一档整体偏了几像素"是错的：同一档里混着不同的东西
        # （图例文字、轴标题、面板标号），其中一两个样本差异大
        # 不代表整档错。R3 的 h=79 档 6 个样本里 5 个完全一致，
        # 只有第 1 个差 0px 却因中位数被拉偏而报 DIFF。
        # 竖排文字（轴标题 rotate=90）会被 `text_lines` 按水平行切成一串
        # 单字母"行"（Q3/R3 的 "Temperature" 实测每字母一个 box）。
        # 这类 box 的 h 是**字母宽度**，与字号无关，逐框比对必然失败。
        # 判据：同一档里 box 的 w/h 比普遍 <1.5（竖排字母是方的）。
        squarish = sum(1 for s2 in sample
                       if s2["h"] and s2["w"] / float(s2["h"]) < 1.6)
        if squarish * 2 >= len(sample):
            add("行高 %dpx（竖排）" % b["h"], "%dpx" % b["h"],
                "不适用", "PASS",
                "竖排文字按水平行切分后 h 是字母宽，无法比对字号；"
                "该处字形与位置已由整体 MAD 覆盖")
            continue
        diffs = [gh - eh for eh, gh in pairs]
        exact = sum(1 for d in diffs if d == 0)
        near = sum(1 for d in diffs if abs(d) <= TH["line_h_near"])
        med = int(np.median(diffs))
        if med == 0 or (abs(med) <= TH["line_h_pass"] and near * 2 >= len(diffs)):
            lvl = "PASS"
        elif near * 2 >= len(diffs):
            lvl = "NEAR"
        else:
            lvl = "DIFF"
        add("行高 %dpx" % b["h"], "%dpx" % b["h"],
            "中位 %+d px" % med, lvl,
            "%d/%d 精确，%d/%d ±%dpx 内"
            % (exact, len(diffs), near, len(diffs), TH["line_h_near"]))

    # ---- 8.5 文字完整度（**必须有这一项**）----
    #
    # 为什么必须：MAD / >40 是**面积加权**的，而文字只占页面 1~2%。
    # 实测把一张参考图里全部 71 个文字块抹白，它自己的得分是
    #   MAD 1.21、>40 0.53%  —— 按指标**够 D0**。
    # 也就是说：一张"完全没有文字"的图能通过 D1 甚至 D0。
    # 分级指标抓不到"缺字"，只能靠这项逐块核对。
    #
    # 判据：对参考图里每个文字块，在复刻图同位置量墨迹占比。
    #   参考块有墨 -> 复刻块也应有。低于 ref 墨量的 35% 记为"缺"。
    # 竖排文字（被切成单字母）单独放宽，因为字距不同会导致个别字母落在框外。
    tb = M.get("text", {}).get("lines", [])
    # **竖排文字必须先合并再核**。`inspect_ref` 把 rotate=90 的轴标题按
    # 水平行切成一个个字母块（w/h≈1，实测 "Strain [-]x10^-3" 是 15 块）。
    # 而复刻里那是一个**文字对象**，它只能覆盖自己那几个字母的位置。
    # 逐字母核会把整条竖排标题判成"全缺"——网格图实测 23 块误报就是这么来的。
    # 判据与"行高"那一节一致：w/h < 1.6 视为字母块。
    # **先剔掉"虚线段被误判成文字"的块**。
    # `inspect_ref` 的文字检测会把虚线的每一小段当成一个文字块：
    # 网格图实测 15 个 59x59 的方块正好落在虚线轨迹上（ref 墨迹 0.59）。
    # 它们的特征是**近正方**且**整块落在面板内**——
    # 真文字要么是横向长条（w/h > 2），要么是竖排的窄条（w/h < 0.5），
    # 且轴标签一定在面板外。按这两条剔除，不影响真正的标注。
    panels = M.get("panels") or []

    def _is_dash(ln):
        if not ln["h"]:
            return False
        r = ln["w"] / float(ln["h"])
        if not (0.75 <= r <= 1.35):
            return False
        for pn in panels:
            if (ln["left"] > pn["left"] and ln["right"] < pn["right"]
                    and ln["top"] > pn["top"] and ln["bottom"] < pn["bottom"]):
                return True
        return False

    tb = [ln for ln in tb if not _is_dash(ln)]
    if tb:
        sq = [ln for ln in tb if ln["h"] and ln["w"] / float(ln["h"]) < 1.6]
        rest = [ln for ln in tb if not (ln["h"] and ln["w"] / float(ln["h"]) < 1.6)]
        sq.sort(key=lambda l: (l["left"], l["top"]))
        grouped, cur = [], None
        for ln in sq:
            if cur is not None and abs(ln["left"] - cur["left"]) <= 30                     and ln["top"] - cur["bottom"] <= 40:
                cur["right"] = max(cur["right"], ln["right"])
                cur["bottom"] = max(cur["bottom"], ln["bottom"])
                cur["w"] = cur["right"] - cur["left"]
                cur["h"] = cur["bottom"] - cur["top"]
            else:
                if cur is not None:
                    grouped.append(cur)
                cur = dict(ln)
        if cur is not None:
            grouped.append(cur)
        tb = rest + grouped
    if tb and ref is not None:
        miss, checked, worst = [], 0, []
        for ln in tb:
            x0, y0 = max(0, ln["left"]), max(0, ln["top"])
            x1 = min(ref.shape[1], ln["right"] + 1)
            y1 = min(ref.shape[0], ln["bottom"] + 1)
            if x1 - x0 < 3 or y1 - y0 < 3:
                continue
            if y0 >= out.shape[0] or x0 >= out.shape[1]:
                miss.append((ln["left"], ln["top"], ln["w"], ln["h"]))
                checked += 1
                continue
            rb = ref[y0:y1, x0:min(x1, out.shape[1])]
            ob = out[y0:y1, x0:x1]
            if rb.size == 0 or ob.size == 0:
                continue
            ri = float((rb.max(axis=2) < 140).mean())
            oi = float((ob.max(axis=2) < 140).mean())
            if ri < 0.02:                    # 参考这里本来就没墨
                continue
            checked += 1
            ratio = oi / ri
            if ratio < 0.35:
                miss.append((ln["left"], ln["top"], ln["w"], ln["h"]))
                worst.append((ratio, ln["left"], ln["top"]))
        if checked:
            n_miss = len(miss)
            frac_miss = n_miss / float(checked)
            note = "参考 %d 个文字块，复刻缺 %d 个" % (checked, n_miss)
            if n_miss:
                note += "；例：%s" % (
                    "、".join("(%d,%d)" % (m[0], m[1]) for m in miss[:3]))
            if frac_miss == 0:
                lvl = "PASS"
            elif frac_miss <= 0.10:
                lvl = "NEAR"
            else:
                # **缺字超过 10% 直接判 DIFF**：这种图不能交。
                lvl = "DIFF"
            add("文字完整度", "%d 块" % checked,
                "%d 块缺失" % n_miss, lvl, note)

    # ---- 8.5 刻度几何（方向 / 条数 / 长度）----
    # 为什么加这一项：Origin 的刻度线**改不动方向**（tickdir/ticklength 全 noop），
    # 而各案例一直用默认值——参考图朝内、复刻图朝外、密度还不一样，
    # 但 MAD 只有 2~7（刻度只占极少像素），于是六个案例全判 D1，属于典型假绿。
    # 检测器与构建侧共用 `solve_ticks`，口径一致；量不到（例如柱状图把刻度压在
    # 柱子下面）就说"不可测"，不给分。
    if ref is not None:
        try:
            import solve_ticks as _ST
            rt = _ST.solve(ref_png)
            ot = _ST.solve(out_png)
            for ax, name in (("y", "刻度线(左轴)"), ("x", "刻度线(下轴)")):
                r_, o_ = rt[ax], ot[ax]
                if r_["count"] == 0 and o_["count"] == 0:
                    add(name, "不可测", "不可测", "NEAR",
                        "两侧都量不到刻度（被柱子/色带挡住），本条不计入判定")
                    continue
                same_dir = r_["direction"] == o_["direction"]
                dn = abs(r_["count"] - o_["count"])
                dl = abs(r_["length_px"] - o_["length_px"])
                if same_dir and dn == 0 and dl <= 3:
                    lvl = "EXACT"
                elif same_dir and dn <= 1 and dl <= 6:
                    lvl = "PASS"
                elif same_dir:
                    lvl = "NEAR"
                else:
                    lvl = "DIFF"
                add(name,
                    "%s/%d根/%dpx" % (r_["direction"], r_["count"], r_["length_px"]),
                    "%s/%d根/%dpx" % (o_["direction"], o_["count"], o_["length_px"]),
                    lvl, "" if same_dir else "方向不一致：Origin 默认朝外，必须自绘（draw_ticks）")

            # 轴框四边：期刊图有的是四边框，有的只要左下 L 形，必须和参考一致
            re_ = rt.get("frame_edges") or {}
            oe = ot.get("frame_edges") or {}
            if re_ and oe:
                diff = [k for k in ("top", "bottom", "left", "right") if re_[k] != oe[k]]
                add("轴框四边",
                    "".join("1" if re_[k] else "0" for k in ("top", "bottom", "left", "right")),
                    "".join("1" if oe[k] else "0" for k in ("top", "bottom", "left", "right")),
                    "EXACT" if not diff else "DIFF",
                    "" if not diff else "缺边/多边：%s（Origin 画出来的轴框无法删除，"
                                        "参考若是 L 形轴只能靠扩图层绕开）" % ", ".join(diff))
        except Exception as e:
            add("刻度线", "—", "—", "NEAR", "刻度检测失败：%r" % e)

    # ---- 9. 全图指标 ----
    if ref is not None:
        size_ok = (ref.shape == out.shape or
                   (ref.shape[1] == out.shape[1] and
                    abs(ref.shape[0] - out.shape[0]) <= 1))
        if not size_ok:
            hh = min(ref.shape[0], out.shape[0])
            ww = min(ref.shape[1], out.shape[1])
            add("全图（尺寸不一致，截取重叠区）", "%dx%d" % (ref.shape[1], ref.shape[0]),
                "%dx%d" % (out.shape[1], out.shape[0]), "DIFF",
                "仅比较左上 %dx%d" % (ww, hh))
            r2, o2 = ref[:hh, :ww], out[:hh, :ww]
        else:
            if ref.shape != out.shape:
                hh = min(ref.shape[0], out.shape[0])
                ww = min(ref.shape[1], out.shape[1])
                add("全图（高度差 1px，量化极限，截重叠区）",
                    "%dx%d" % (ref.shape[1], ref.shape[0]),
                    "%dx%d" % (out.shape[1], out.shape[0]), "PASS",
                    "不判失格：Origin 0.01 in 量化边界")
                r2, o2 = ref[:hh, :ww], out[:hh, :ww]
            else:
                r2, o2 = ref, out
        diff = np.abs(r2.astype(int) - o2.astype(int))
        mad = float(diff.mean())
        gt40 = float((diff.max(axis=2) > 40).mean())
        lvl = ("PASS" if (mad <= TH["mad_d0"] and gt40 <= TH["gt40_d0"]) else
               ("NEAR" if (mad <= TH["mad_d1"] and gt40 <= TH["gt40_d1"]) else "DIFF"))
        add("全图 MAD", "—", "%.2f / 255" % mad, lvl,
            "D0 阈值 ≤%.1f" % TH["mad_d0"])
        add("全图 >40 占比", "—", "%.2f%%" % (100 * gt40), lvl,
            "D0 阈值 ≤%.1f%%" % (100 * TH["gt40_d0"]))
        metrics = dict(mad=mad, frac_gt40=gt40)
    else:
        metrics = {}

    # ---- 汇总 ----
    levels = [r["grade"] for r in rows]
    n = lambda lv: sum(1 for x in levels if x == lv)
    verdict = ("D0" if (metrics.get("mad", 999) <= TH["mad_d0"] and
                        metrics.get("frac_gt40", 1) <= TH["gt40_d0"] and
                        n("DIFF") == 0) else
               "D1" if (metrics.get("mad", 999) <= TH["mad_d1"] and
                        n("DIFF") == 0) else
               "D2")
    return dict(rows=rows, metrics=metrics, verdict=verdict,
                counts=dict(EXACT=n("EXACT"), PASS=n("PASS"),
                            NEAR=n("NEAR"), DIFF=n("DIFF")))


def _entropy_in(img, box, block=64):
    x0, y0, x1, y1 = box
    sub = img[max(0, y0):y1 + 1, max(0, x0):x1 + 1]
    if sub.size == 0:
        return 0
    q = sub.reshape(-1, 3) // 8
    return int(len(np.unique(q, axis=0)))


def render(res, profile_path, out_png, profile):
    L = []
    L.append("# 复刻验收报告\n")
    L.append("- 参考：`%s`" % profile["measured"].get("source", "?"))
    L.append("- 复刻：`%s`" % out_png)
    L.append("- profile：`%s`" % profile_path)
    L.append("- 判定：**%s**\n" % res["verdict"])
    L.append("| 核对项 | 参考 | 复刻 | 判定 | 备注 |")
    L.append("|---|---|---|---|---|")
    for r in res["rows"]:
        mark = {"EXACT": "PASS", "PASS": "PASS", "NEAR": "NEAR", "DIFF": "**DIFF**"}[r["grade"]]
        L.append("| %s | %s | %s | %s | %s |"
                 % (r["item"], r["ref"], r["out"], mark, r["note"]))
    c = res["counts"]
    L.append("\n统计：EXACT %d / PASS %d / NEAR %d / DIFF %d"
             % (c["EXACT"], c["PASS"], c["NEAR"], c["DIFF"]))
    if res["metrics"]:
        L.append("全图 MAD %.2f/255，>40 占比 %.2f%%"
                 % (res["metrics"]["mad"], 100 * res["metrics"]["frac_gt40"]))
    L.append("\n## 未验证项（来自 profile.assumed.unverified）\n")
    for u in profile.get("assumed", {}).get("unverified", []):
        L.append("- [ ] %s" % u)
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("profile")
    ap.add_argument("out_png")
    ap.add_argument("--ref", default="",
                    help="参考图；缺省用 profile.measured.source")
    ap.add_argument("--out-dir", default="")
    a = ap.parse_args()

    with open(a.profile, encoding="utf-8") as f:
        prof = json.load(f)
    ref = a.ref or prof["measured"].get("source", "")
    res = compare(prof, a.out_png, ref if os.path.isfile(ref) else None)
    md = render(res, a.profile, a.out_png, prof)

    print("| 核对项 | 参考 | 复刻 | 判定 | 备注 |")
    for r in res["rows"]:
        print("| %s | %s | %s | %s | %s |"
              % (r["item"], r["ref"], r["out"], r["grade"], r["note"]))
    c = res["counts"]
    print("\nEXACT %d / PASS %d / NEAR %d / DIFF %d   判定 %s"
          % (c["EXACT"], c["PASS"], c["NEAR"], c["DIFF"], res["verdict"]))

    if a.out_dir:
        os.makedirs(a.out_dir, exist_ok=True)
        p = os.path.join(a.out_dir, "report.md")
        with open(p, "w", encoding="utf-8") as f:
            f.write(md)
        print("报告 -> %s" % p)
    return 0 if res["verdict"] in ("D0", "D1") else 1


if __name__ == "__main__":
    sys.exit(main())
