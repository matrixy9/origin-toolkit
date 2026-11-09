# -*- coding: utf-8 -*-
"""solve_axis_range.py —— 从刻度标签的像素位置反算坐标轴范围。

## 为什么需要这个

在这之前，`xlim` / `ylim` 是**手工写进 build 脚本的常数**
（P5 写 `(0,140)`/`(60,1600)`，P6 写 `(0,67)`/`(0,540)`）。
这违反技能自己的第一条硬规矩：「任何几何常数都不能内联在 build 脚本里」。

本工具把这一步变成计算：**你用眼睛读出刻度数字**（"0, 100, 200 ..."，这是
只有人能做的事），工具负责把像素位置拟合成坐标映射，反算出面板边界处
对应的数值。

## 分工（与 profile 的 measured/assumed 一致）

| 谁 | 做什么 |
|---|---|
| 人 / agent | 读出每个刻度上的数字，按顺序给人 |
| 本工具 | 定位这些数字的像素位置 → 拟合 → 给出 xlim/ylim |

数字必须按**从下到上**（y 轴）或**从左到右**（x 轴）给出，工具按位置排序
后一一对应。

## 顺带解决：自动判别 log 轴

`inspect_ref.py` 分不出线性轴和 log 轴。本工具对两种模型都拟合，
用残差比较：

- 线性：value = a·p + b
- log：   log10(value) = a·p + b

哪个残差小选哪个。**不靠刻度间距的目测**（log 轴上前几个刻度的间距
也可能很规律，尤其是只截取了一个数量级的一小段）。

## 用法

    # 线性轴
    python solve_axis_range.py --profile p.json \
        --panel 1 --y-labels 0 100 200 300 400 500 \
        --x-labels 0 10 20 30 40 50 60

    # log 轴（标签直接写真实值）
    python solve_axis_range.py --profile p.json --panel 1 \
        --y-labels 100 200 400 800 1600

    # 输出可直接粘进 profile 的 JSON
    python solve_axis_range.py ... --json

    # 自检（不需要 Origin）
    python solve_axis_range.py --selftest
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


# ==========================================================================
# 定位刻度标签块
# ==========================================================================

def _blocks(profile):
    """profile 里所有文字块，按 (left, top) 排序。"""
    out = []
    for ln in profile["measured"].get("text", {}).get("lines", []):
        out.append(dict(left=ln["left"], right=ln["right"],
                        top=ln["top"], bottom=ln["bottom"],
                        w=ln["w"], h=ln["h"],
                        cx=(ln["left"] + ln["right"]) / 2.0,
                        cy=(ln["top"] + ln["bottom"]) / 2.0))
    return out


def _same_size(blocks, tol=4):
    """留下**字号一致**的那一组块。

    刻度数字的字号统一；轴标题、标注、面板标号的字号通常不同。
    判据用块高度 h 的众数（Origin 会把字号量化到像素，同字号 h 完全相同），
    允许 tol 像素误差。同尺寸数量最多的一组胜出；并列时取 h 较小者
    （刻度数字通常比轴标题小）。
    """
    if not blocks:
        return []
    groups = []
    for b in blocks:
        for g in groups:
            if abs(b["h"] - g[0]["h"]) <= tol:
                g.append(b)
                break
        else:
            groups.append([b])
    groups.sort(key=lambda g: (-len(g), np.median([x["h"] for x in g])))
    # **不在这里决定顺序**。调用方要按 cy / cx 排（它们才知道是哪个轴）。
    # 早期版本这里按 (left, top) 排，导致 y 轴块顺序乱掉，
    # 反解出的 ylim 从 (0,540) 变成 (71,450)，残差 0.24（P6 回归）。
    return list(groups[0])


def y_tick_blocks(blocks, panel, gap=90):
    """y 轴刻度标签：在面板**左侧**、垂直方向上分散且不重叠的那些块。

    判据：右缘在面板左边之内（允许一点余量），且横向不与面板重叠。
    `gap` 是"离面板多远算外部"的余量，避免把框内的面板标号 (a) 算进来。
    """
    # 严格判据：块的**右缘**在面板左侧之外。竖排轴标题也在面板左边，
    # 但它离面板更远（实测刻度右缘距面板 ~26px，标题右缘距面板 ~210px），
    # 所以用"右缘距面板 ≤ gap"就能把标题排除。再叠一层字号过滤兜底。
    # **必须同时按纵向范围过滤**。只按 x 过滤时，多面板纵向堆叠的图会把
    # 下方面板的刻度标签一起收进来：实测 2x2 布局（面板 1 在 y[380,2074]、
    # 面板 3 在 y[2495,4189]）会检出 16 个块而不是 8 个，
    # `--y-labels` 给 8 个就对不上，直接报错退出。
    # 这是 P10 发现的：单面板和横向并排都不会暴露，只有纵向堆叠会。
    out = [b for b in blocks
           if panel["left"] - gap <= b["right"] <= panel["left"]
           and b["left"] > 0
           and panel["top"] - 40 <= b["cy"] <= panel["bottom"] + 40]
    # **先按行合并，再按字号过滤**。顺序反了会在"数字被切成单字符"的图上
    # 失败：inspect_ref 把 `1600` 切成 h=100 的"1"与 h=42 的"0"，
    # 两者字号不同，先过滤就会把数字整行丢掉，只剩竖排标题
    # （P5 复杂图实测：y 轴候选块一个都不剩）。
    out.sort(key=lambda b: b["cy"])
    merged = []
    for b in out:
        if merged and abs(b["cy"] - merged[-1]["cy"]) < max(
                b["h"], merged[-1]["h"]) * 0.6:
            m = merged[-1]
            m["left"] = min(m["left"], b["left"])
            m["right"] = max(m["right"], b["right"])
            m["top"] = min(m["top"], b["top"])
            m["bottom"] = max(m["bottom"], b["bottom"])
            m["cx"] = (m["left"] + m["right"]) / 2.0
            m["cy"] = (m["top"] + m["bottom"]) / 2.0
            m["n"] = m.get("n", 1) + 1
        else:
            merged.append(dict(b, n=1))
    # 合并后**行高**取该行所有块的并集高度（才是真正的字号证据）
    return _same_size(merged)


def x_tick_blocks(blocks, panel, gap=90):
    """x 轴刻度标签：在面板**下方**的那些块。"""
    # 刻度数字紧贴面板下方；轴标题更低（实测刻度 top-bottom 距面板
    # 27~87px，标题距面板 140px 以上）。用 (bottom - top) 区分。
    # 同样要限制横向范围：2x2 布局里右边面板的 x 标签与左边面板同高，
    # 不限 x 会把两个面板的标签混在一起。
    cand = [b for b in blocks
            if panel["bottom"] < b["top"] <= panel["bottom"] + gap
            and panel["left"] - 60 <= b["cx"] <= panel["right"] + 60]
    if not cand:
        cand = [b for b in blocks
                if panel["bottom"] < b["top"] <= panel["bottom"] + gap * 3
                and panel["left"] - 60 <= b["cx"] <= panel["right"] + 60]
    # 按"离面板最近的那一档 top"取值，避免把更低的轴标题拉进来
    cand.sort(key=lambda b: b["top"])
    nearest = cand[0]["top"] if cand else 0
    out = [b for b in cand if b["top"] - nearest <= 12]
    out.sort(key=lambda b: b["cx"])
    merged = []
    for b in out:
        if merged and b["left"] - merged[-1]["right"] < max(
                b["h"], merged[-1]["h"]) * 0.8:
            m = merged[-1]
            m["left"] = min(m["left"], b["left"])
            m["right"] = max(m["right"], b["right"])
            m["top"] = min(m["top"], b["top"])
            m["bottom"] = max(m["bottom"], b["bottom"])
            m["cx"] = (m["left"] + m["right"]) / 2.0
            m["cy"] = (m["top"] + m["bottom"]) / 2.0
        else:
            merged.append(dict(b))
    return _same_size(merged)


# ==========================================================================
# 拟合
# ==========================================================================

def fit_axis(pos_px, values):
    """给出像素位置与数值，判断线性/log，返回轴映射。

    pos_px 与 values 一一对应（已按位置排好序）。
    返回 dict(scale, a, b, rms, rms_lin, rms_log)
    """
    p = np.asarray(pos_px, dtype=float)
    v = np.asarray(values, dtype=float)
    res = dict(scale=None, a=None, b=None, rms=None,
               rms_lin=None, rms_log=None, n=len(v))

    if len(v) < 2:
        return res

    def _fit(y):
        # 最小二乘 y = a*p + b
        A = np.vstack([p, np.ones_like(p)]).T
        (a, b), *_ = np.linalg.lstsq(A, y, rcond=None)
        pred = a * p + b
        rms = float(np.sqrt(np.mean((y - pred) ** 2)))
        return a, b, rms

    a1, b1, r1 = _fit(v)
    res["rms_lin"] = r1

    # **相对误差的分母不能用 value**：刻度里第一个值常是 0，
    # 除以它会得到几百万的假残差（实测 ylim 从 0 起时残差报 7.5e6）。
    # 改用**量程**做归一化：分母 = max(|v|) - min(|v|)，物理意义是
    # "残差占整个轴跨度的比例"，对 0 起点的轴同样成立。
    span = float(np.max(np.abs(v)) - np.min(np.abs(v)))
    if span <= 0:
        span = float(np.max(np.abs(v))) or 1.0

    # log 模型：要求所有 value > 0，且不全相等
    if np.all(v > 0) and len(np.unique(v)) > 1:
        a2, b2, r2 = _fit(np.log10(v))
        res["rms_log"] = r2
    else:
        r2 = np.inf

    # **判据用"归一化残差"**：log 模型的残差单位是"数量级的对数"，
    # 与线性的"数值单位"不可直接比较。用 log 模型反算回真值再算相对误差。
    if res["rms_log"] is not None and res["rms_log"] < np.inf:
        a2, b2, _ = _fit(np.log10(v))
        pred_v = 10 ** (a2 * p + b2)
        r2_rel = float(np.sqrt(np.mean(((pred_v - v) / span) ** 2)))
    else:
        r2_rel = np.inf
    r1_rel = float(np.sqrt(np.mean(((a1 * p + b1 - v) / span) ** 2)))

    if r2_rel < r1_rel * 0.5:
        res.update(scale="log", a=a2, b=b2, rms=r2_rel)
    else:
        res.update(scale="linear", a=a1, b=b1, rms=r1_rel)
    res["rel_err_lin"] = r1_rel
    res["rel_err_log"] = r2_rel
    return res


def value_at(fit, pos):
    if fit["scale"] == "log":
        return float(10 ** (fit["a"] * pos + fit["b"]))
    return float(fit["a"] * pos + fit["b"])


# ==========================================================================
# 主流程
# ==========================================================================

def _why(found, given, axis):
    """标签数与检出块数不符时的诊断。**必须报错退出**，不能给个凑合的结果。

    这类图是真实存在的边界：`10²`、`10³` 这类**科学计数法刻度**会被
    `inspect_ref` 切碎（上标被当成独立字形），检出的块数对不上。
    此时反解出的轴范围是错的，而错误范围会让整条曲线落在画布外，
    比报错难查得多（P5 复杂图实测：y 轴候选块只剩竖排标题的碎片）。
    """
    raise SystemExit(
        "%s 轴：给了 %d 个标签，但只检出 %d 个刻度块。\n"
        "  常见原因（按概率排）：\n"
        "  1. 刻度是科学计数法（10^2 / 10^3）：上标被切成独立字形，\n"
        "     块数对不上。这种情况不支持自动反解，\n"
        "     请用 --debug 看块位置后手工给范围。\n"
        "  2. 刻度数字被拆成单字符且间距过大（--gap 调大试试）。\n"
        "  3. 标签顺序给错（y 轴从下到上，x 轴从左到右）。\n"
        "  4. 面板选错（--panel N）。\n"
        "  先跑 --debug 确认哪一条。"
        % (axis.upper(), given, found))


def _bbox(b):
    """块的最小可序列化 bbox（含中心点）。"""
    return dict(left=round(b["left"], 1), top=round(b["top"], 1),
                right=round(b["right"], 1), bottom=round(b["bottom"], 1),
                w=round(b["w"], 1), h=round(b["h"], 1),
                cx=round(b["cx"], 1), cy=round(b["cy"], 1))


def right_tick_blocks(blocks, panel, gap=140):
    """右侧 Y 轴刻度标签：块在面板**右缘之外**、且纵向在面板范围内。

    双 Y 轴的第二条轴常画在右边。这些块离面板更远（实测 29~250px），
    不能用左侧那套 `<= gap` 判据，要反过来用 `>=`。
    竖排的右轴标题会落在更外面，靠 `_same_size` 的众数分组排除。
    """
    out = [b for b in blocks
           if panel["right"] < b["left"] <= panel["right"] + gap
           and b["top"] >= panel["top"] - 40
           and b["bottom"] <= panel["bottom"] + 40]
    out.sort(key=lambda b: b["cy"])
    merged = []
    for b in out:
        if merged and abs(b["cy"] - merged[-1]["cy"]) < max(
                b["h"], merged[-1]["h"]) * 0.6:
            m = merged[-1]
            m["left"] = min(m["left"], b["left"])
            m["right"] = max(m["right"], b["right"])
            m["top"] = min(m["top"], b["top"])
            m["bottom"] = max(m["bottom"], b["bottom"])
            m["cx"] = (m["left"] + m["right"]) / 2.0
            m["cy"] = (m["top"] + m["bottom"]) / 2.0
        else:
            merged.append(dict(b))
    return _same_size(merged) if merged else []


def solve(profile, panel_idx=1, y_labels=None, x_labels=None, y2_labels=None):
    M = profile["measured"]
    panels = M.get("panels") or []
    if not panels:
        raise SystemExit("profile 里没有 panels")
    if not (1 <= panel_idx <= len(panels)):
        raise SystemExit("panel 只有 %d 个" % len(panels))
    P = panels[panel_idx - 1]
    blocks = _blocks(profile)

    out = {"panel": panel_idx, "panel_rect": dict(
        left=P["left"], top=P["top"], right=P["right"], bottom=P["bottom"])}

    if y_labels:
        bs = y_tick_blocks(blocks, P)
        if len(bs) != len(y_labels):
            _why(len(bs), len(y_labels), "y")
        # y 轴像素自上而下增大，标签是从下到上给的 -> 反转
        bs_top_down = bs
        vals_top_down = list(y_labels)[::-1]
        fit = fit_axis([b["cy"] for b in bs_top_down], vals_top_down)
        fit["top_value"] = value_at(fit, P["top"])
        fit["bottom_value"] = value_at(fit, P["bottom"])
        # 同时输出**完整 bbox**：下游 `origin_prims.draw_tick_labels`
        # 要靠它把刻度数字放回原位置。只给中心点不够——文字的锚点是
        # "墨迹左上角"，右对齐的 y 标签和居中的 x 标签定位方式不同。
        fit["blocks"] = [_bbox(b) for b in bs_top_down]
        out["y"] = fit

    if x_labels:
        bs = x_tick_blocks(blocks, P)
        if len(bs) != len(x_labels):
            _why(len(bs), len(x_labels), "x")
        fit = fit_axis([b["cx"] for b in bs], x_labels)
        fit["left_value"] = value_at(fit, P["left"])
        fit["right_value"] = value_at(fit, P["right"])
        fit["blocks"] = [_bbox(b) for b in bs]
        out["x"] = fit

    if y2_labels:
        bs = right_tick_blocks(blocks, P)
        if len(bs) != len(y2_labels):
            _why(len(bs), len(y2_labels), "y2")
        vals_top_down = list(y2_labels)[::-1]
        fit = fit_axis([b["cy"] for b in bs], vals_top_down)
        fit["top_value"] = value_at(fit, P["top"])
        fit["bottom_value"] = value_at(fit, P["bottom"])
        fit["blocks"] = [_bbox(b) for b in bs]
        out["y2"] = fit

    return out


def _nice(v, tol=0.02):
    """反解值 -> 人类会写的整洁值。

    反解出 `-0.5588 / 530.8` 这种数是正常的：刻度标签本身有 1px 的
    定位误差，而 1px 在 2763px 高的面板上折合约 0.1~0.2 个刻度间隔。
    但写进 build 脚本时应该用 `0 / 540`（真值就是整数）。

    规则：先试最近的整数、0.5、0.1；相对误差在 tol 内就采用，
    否则保留 4 位有效数字（说明参考图的轴确实不是整洁值，要老实记录）。
    """
    # **容差要严**。实测对照图反解出 `-0.56 / 530.8`，真值是 `0 / 530.1`：
    # 上界只差 0.13%，取整到 531 反而更远。所以只有当"取整后仍落在
    # 反解误差之内"才取整，否则老实保留小数。
    #
    # 1px 的标签定位误差 ≈ 面板高度的 1/2763，折合到数值约 0.2 个单位。
    # 用 `abs(v)*0.005`（0.5%）作容差，比这稍宽一点但不至于把 530.8 变 531。
    # 容差 **只按相对误差**，不加绝对下限。加了 `q*0.5` 会让 -0.56 取整到
    # -1（差 0.44 < 0.5），而真实下界通常是 0 —— 这种"为了整洁而引入
    # 0.5 个单位误差"的做法比保留小数更糟。
    ref = max(abs(v), 1.0)
    for q in (1.0, 0.5, 0.1):
        r = round(v / q) * q
        if abs(r - v) <= ref * 0.005:
            return float(r)
    return round(v, 3)


def report(res):
    P = res["panel_rect"]
    print("面板 %d  像素 x[%d,%d] y[%d,%d]"
          % (res["panel"], P["left"], P["right"], P["top"], P["bottom"]))
    for ax in ("y", "x"):
        f = res.get(ax)
        if not f:
            continue
        print("\n%s 轴：模型 = %s，样本 %d 个，残差(相对) %.4f"
              % (ax.upper(), f["scale"], f["n"], f["rms"]))
        print("  线性模型相对误差 %.4f / log 模型 %.4f  -> 选用 %s"
              % (f["rel_err_lin"], f["rel_err_log"], f["scale"]))
        print("  刻度块像素位置 %s" % f["blocks"])
        if ax == "y":
            lo, hi = f["bottom_value"], f["top_value"]
            print("  ==> ylim = (%.4g, %.4g)   # 下界, 上界"
                  % (lo, hi))
            nlo, nhi = _nice(lo), _nice(hi)
            if (nlo, nhi) != (lo, hi):
                print("      建议写 (%.4g, %.4g)   # 取整到整洁值"
                      % (nlo, nhi))
        else:
            lo, hi = f["left_value"], f["right_value"]
            print("  ==> xlim = (%.4g, %.4g)   # 左界, 右界"
                  % (lo, hi))
            nlo, nhi = _nice(lo), _nice(hi)
            if (nlo, nhi) != (lo, hi):
                print("      建议写 (%.4g, %.4g)   # 取整到整洁值"
                      % (nlo, nhi))
        if f["rms"] > 0.02:
            print("  !!! 残差偏大（>2%%）：标签顺序给错了？或面板里有非刻度文字")


def selftest():
    """造已知真值的像素位置，反解应回到真值。"""
    ok = 0
    cases = []

    # 线性：y 从 0..540，面板 top=333 bottom=3095
    top, bot = 333.0, 3095.0
    vals = [0, 100, 200, 300, 400, 500]
    pos = [bot - (v - 0) / 540.0 * (bot - top) for v in vals]
    cases.append(("线性 y", pos, vals, "linear", 0.0, 540.0))

    # log：y 从 60..1600
    lo, hi = 60.0, 1600.0
    vals2 = [100, 200, 400, 800, 1600]
    pos2 = [bot - (np.log10(v) - np.log10(lo))
            / (np.log10(hi) - np.log10(lo)) * (bot - top) for v in vals2]
    cases.append(("log y", pos2, vals2, "log", lo, hi))

    print("闭环自检（已知像素位置 -> 反解轴范围）")
    for name, pos_, vals_, want_scale, want_lo, want_hi in cases:
        f = fit_axis(pos_, vals_)
        lo_v = value_at(f, bot)   # 面板底部
        hi_v = value_at(f, top)   # 面板顶部
        e_lo = abs(lo_v - want_lo) / max(abs(want_lo), 1e-9)
        e_hi = abs(hi_v - want_hi) / max(abs(want_hi), 1e-9)
        hit = (f["scale"] == want_scale and e_lo < 0.02 and e_hi < 0.02)
        ok += hit
        print("  %-8s 判定=%-6s 反解=[%.4g, %.4g] 真值=[%.4g, %.4g] %s"
              % (name, f["scale"], lo_v, hi_v, want_lo, want_hi,
                 "OK" if hit else "MISS"))
    print("\n闭环 %d/%d" % (ok, len(cases)))
    print("（纯几何反解，不读 env.json，与环境指纹无关）")
    return ok == len(cases)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=None)
    ap.add_argument("--panel", type=int, default=1)
    ap.add_argument("--y-labels", nargs="*", type=float, default=None,
                    help="y 轴刻度数字，**从下到上**给")
    ap.add_argument("--x-labels", nargs="*", type=float, default=None,
                    help="x 轴刻度数字，**从左到右**给")
    ap.add_argument("--y2-labels", nargs="*", type=float, default=None,
                    help="右侧 Y 轴刻度值（双 Y 轴用），从下到上")
    ap.add_argument("--gap", type=int, default=90)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()

    if a.selftest:
        return 0 if selftest() else 1
    if not a.profile:
        ap.error("需要 --profile")

    with open(a.profile, encoding="utf-8") as f:
        prof = json.load(f)

    if a.debug:
        P = prof["measured"]["panels"][a.panel - 1]
        blocks = _blocks(prof)
        print("面板 x[%d,%d] y[%d,%d]"
              % (P["left"], P["right"], P["top"], P["bottom"]))
        print("\ny 轴候选块（面板左侧）:")
        for b in y_tick_blocks(blocks, P, a.gap):
            print("  cy=%6.1f  x[%4d,%4d] w=%3d h=%3d"
                  % (b["cy"], b["left"], b["right"], b["w"], b["h"]))
        print("\nx 轴候选块（面板下方）:")
        for b in x_tick_blocks(blocks, P, a.gap):
            print("  cx=%6.1f  y[%4d,%4d] w=%3d h=%3d"
                  % (b["cx"], b["top"], b["bottom"], b["w"], b["h"]))
        return 0

    res = solve(prof, a.panel, a.y_labels, a.x_labels,
                a.y2_labels)
    if a.json:
        print(json.dumps(res, indent=1, ensure_ascii=False, default=float))
    else:
        report(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
