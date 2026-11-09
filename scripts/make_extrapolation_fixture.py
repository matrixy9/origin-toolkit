# -*- coding: utf-8 -*-
"""make_extrapolation_fixture.py —— 造一张"同族但不属于两个已知案例"的
测试图，用于外推测试（P5）。

## 为什么需要这个

两个已完成案例（R3/Q3）都是"照着开发者自己的图复刻"，这证明不了技能
可迁移——开发者在测试时脑子里有全部答案。

真正能说明问题的是：**给一张从没见过的新图，只给技能，能不能做对。**
所以这里用 matplotlib 合成一张新图，它的族内特征（多面板、色带、
双 Y 轴、图例、标注、位图插图）与目标族一致，但**所有具体参数是随机
生成的**，并且参数被写到一份单独的 ground_truth.json 里，测试时不给
被测试方看。

## 刻意设计的难点（覆盖技能声称能处理的范围）

1. 3 个面板（不是 1 个也不是 8 个）—— 测试网格推断
2. 一条 log 轴 —— 测试坐标换算
3. 两条填充带（一条 fill-to-next，一条填到轴底）—— 测试填充
4. 一个位图插图 —— 测试图片对象
5. 双 Y 轴 —— 测试多轴
6. 中文以外的西文标注 + 一个希腊字母 —— 测试富文本

## 用法

    python make_extrapolation_fixture.py --out /tmp/fixture --seed 20261101
    # 产出
    #   REF_extrapolate.png       被测图
    #   data.csv                  数据
    #   inset.png                 位图素材
    #   ground_truth.json         **不要给被测试方看**
"""
from __future__ import annotations

import argparse
import json
import os

import numpy as np


# ==========================================================================
# 随机参数：全部写进 ground_truth，供独立核对
# ==========================================================================

def make_params(rng, level="hard"):
    if level == "easy":
        # 只有核心几何：单面板、线性轴、两条曲线、文字标注。
        # 刻意去掉 log 轴/位图/图例/色带 —— 这些在 P5 里各自是一个
        # 独立的失败点，混在一起时无法判断是哪一项拉低了 MAD。
        w_in, h_in, dpi = 8.00, 5.60, 600
        return dict(
            dpi=dpi, w_in=w_in, h_in=h_in, level=level,
            w_px=int(round(w_in * dpi)), h_px=int(round(h_in * dpi)),
            n_panel=1,
            panels=[dict(left=0.130, top=0.100, width=0.820, height=0.820)],
            xlim=[0.0, round(rng.uniform(55, 75), 2)],
            ylim=[0.0, round(rng.uniform(480, 620), 1)],
            ylim_log=None,
            colors=dict(
                curve_a=[int(v) for v in rng.integers(25, 70, 3)],
                curve_b=[int(v) for v in rng.integers(150, 200, 3)],
                band1=[255, 255, 255], band2=[255, 255, 255],
                axis_text=[0, 0, 0],
            ),
            fonts=dict(tick=float(rng.choice([9.0, 10.0, 10.5])),
                       axis=float(rng.choice([11.0, 12.0])),
                       panel=float(rng.choice([13.0, 14.0])),
                       legend=10.0),
            inset=None,
            n_legend_items=0,
            annotations=["max = %.1f" % round(rng.uniform(400, 480), 1)],
        )

    if level == "stat":
        # 柱状 + 误差棒。这两项在 P10 之前**完全没有代码**：
        # 原生柱状的宽度不可控（见 origin_prims.add_bar_series 的说明），
        # 原生误差棒根本不存在（25 个候选全无效）。
        # 所以这张图专门压这两条自绘路径：柱宽必须等于 width_frac，
        # 误差棒的帽宽必须等于 cap_frac。
        w_in, h_in, dpi = 9.00, 6.00, 600
        nb = 6
        vals = [round(float(v), 1) for v in rng.uniform(18, 46, nb)]
        errs = [round(float(v), 2) for v in rng.uniform(1.6, 3.4, nb)]
        return dict(
            dpi=dpi, w_in=w_in, h_in=h_in, level=level,
            w_px=int(round(w_in * dpi)), h_px=int(round(h_in * dpi)),
            n_panel=1,
            panels=[dict(left=0.125, top=0.105, width=0.820, height=0.805)],
            xlim=[0.0, float(nb + 1)],
            ylim=[0.0, round(max(vals) + max(errs) + 8.0, 1)],
            ylim_log=None,
            colors=dict(
                curve_a=[int(v) for v in rng.integers(60, 120, 3)],
                curve_b=[int(v) for v in rng.integers(150, 205, 3)],
                band1=[255, 255, 255], band2=[255, 255, 255],
                axis_text=[0, 0, 0],
            ),
            fonts=dict(tick=float(rng.choice([9.5, 10.0, 10.5])),
                       axis=float(rng.choice([11.0, 12.0])),
                       panel=float(rng.choice([13.0, 14.0])),
                       legend=10.0),
            inset=None, n_legend_items=0,
            annotations=["n = %d" % nb],
            bar=dict(n=nb, width_frac=0.56,
                     values=vals, err=errs, cap_frac=0.34),
        )

    if level == "multi4":
        # 4 个面板（2x2）+ 右下角面板带**双 Y 轴**。
        # hard 是 3 面板单轴、mesh 是 1 面板双轴 —— 组合起来没测过。
        w_in, h_in, dpi = 10.00, 7.50, 600
        panels = []
        for r in range(2):
            for c in range(2):
                panels.append(dict(left=0.095 + c * 0.470,
                                   top=0.085 + r * 0.470,
                                   width=0.380, height=0.375))
        return dict(
            dpi=dpi, w_in=w_in, h_in=h_in, level=level,
            w_px=int(round(w_in * dpi)), h_px=int(round(h_in * dpi)),
            n_panel=4, panels=panels,
            xlim=[0.0, round(rng.uniform(50, 90), 2)],
            ylim=[0.0, round(rng.uniform(30, 50), 1)],
            ylim2=[0.0, round(rng.uniform(120, 180), 1)],
            ylim_log=None,
            colors=dict(
                curve_a=[int(v) for v in rng.integers(20, 70, 3)],
                curve_b=[int(v) for v in rng.integers(150, 205, 3)],
                band1=[int(v) for v in rng.integers(215, 240, 3)],
                band2=[int(v) for v in rng.integers(190, 230, 3)],
                axis_text=[0, 0, 0],
            ),
            fonts=dict(tick=float(rng.choice([8.5, 9.0, 9.5])),
                       axis=float(rng.choice([10.0, 11.0])),
                       panel=float(rng.choice([12.0, 13.0])),
                       legend=9.0),
            inset=None, n_legend_items=0,
            annotations=[],
            dual_panels=[3],          # 右下角面板带右轴
        )

    if level == "mesh":
        # 专门覆盖**从没被真实图验证过**的三个特征：
        #   散点符号、虚线、双侧 Y 轴（左右各一套刻度和标题）。
        # easy 只验几何，hard 只验 log/色带/位图/图例；
        # mesh 补上"代码里有但没实测"的那部分。
        w_in, h_in, dpi = 9.00, 6.20, 600
        return dict(
            dpi=dpi, w_in=w_in, h_in=h_in, level=level,
            w_px=int(round(w_in * dpi)), h_px=int(round(h_in * dpi)),
            n_panel=1,
            panels=[dict(left=0.140, top=0.110, width=0.720, height=0.800)],
            xlim=[0.0, round(rng.uniform(90, 120), 2)],
            ylim=[0.0, round(rng.uniform(40, 60), 1)],
            ylim2=[0.0, round(rng.uniform(180, 240), 1)],
            ylim_log=None,
            colors=dict(
                curve_a=[int(v) for v in rng.integers(20, 70, 3)],
                curve_b=[int(v) for v in rng.integers(150, 205, 3)],
                band1=[255, 255, 255], band2=[255, 255, 255],
                axis_text=[0, 0, 0],
            ),
            fonts=dict(tick=float(rng.choice([9.5, 10.0, 10.5])),
                       axis=float(rng.choice([11.0, 12.0])),
                       panel=13.0, legend=10.0),
            inset=None,
            n_legend_items=2,
            n_scatter=int(rng.integers(14, 20)),
            dash=(6.0, 3.0),
            annotations=["fit: y = a+bx"],
            markers=dict(curve="circle", scatter="square"),
        )

    n_panel = 3
    w_in, h_in = 11.20, 7.40
    dpi = 600
    return dict(
        dpi=dpi, w_in=w_in, h_in=h_in, level=level,
        w_px=int(round(w_in * dpi)), h_px=int(round(h_in * dpi)),
        n_panel=n_panel,
        # 面板矩形（页面比例）
        panels=[dict(left=0.075, top=0.070 + i * 0.305,
                     width=0.860, height=0.245) for i in range(n_panel)],
        xlim=[0.0, round(rng.uniform(110, 150), 2)],
        ylim_log=[round(10 ** rng.uniform(1.6, 2.2), 3),
                  round(10 ** rng.uniform(2.6, 3.1), 3)],
        colors=dict(
            curve_a=[int(v) for v in rng.integers(30, 90, 3)],
            curve_b=[int(v) for v in rng.integers(120, 190, 3)],
            band1=[int(v) for v in rng.integers(200, 235, 3)],
            band2=[int(v) for v in rng.integers(210, 245, 3)],
            axis_text=[0, 0, 0],
        ),
        fonts=dict(tick=11.0, axis=13.0, panel=16.0, legend=11.5),
        inset=dict(left=0.62, top=0.085, width=0.14, height=0.155),
        n_legend_items=2,
        annotations=["peak A", "ΔT = %.1f K" % round(rng.uniform(18, 42), 1)],
    )


def synth_data(p, rng):
    n = 400
    level = p.get("level")
    x = np.linspace(p["xlim"][0], p["xlim"][1], n)
    if p.get("level") in ("easy", "multi4"):
        y0, y1 = float(p["ylim"][0]), float(p["ylim"][1])
        span = y1 - y0
        ya = (y0 + span * (0.18 + 0.62 * (x / x.max()))
              + span * 0.03 * np.sin(x / x.max() * 4 * np.pi)
              + span * 0.008 * rng.standard_normal(n))
        yb = (y0 + span * (0.10 + 0.40 * (x / x.max()) ** 1.4)
              + span * 0.02 * np.sin(x / x.max() * 5 * np.pi)
              + span * 0.006 * rng.standard_normal(n))
        return x, np.clip(ya, y0, y1), np.clip(yb, y0, y1)
    if p.get("level") == "mesh":
        y0, y1 = float(p["ylim"][0]), float(p["ylim"][1])
        span = y1 - y0
        # 主曲线：平滑上升 + 轻微起伏
        ya = (y0 + span * (0.15 + 0.70 * (x / x.max()) ** 0.8)
              + span * 0.035 * np.sin(x / x.max() * 3 * np.pi))
        # 右轴曲线：换成右轴量纲（与主曲线形状不同，便于目视区分）
        span2 = p["ylim2"][1] - p["ylim2"][0]
        yb = (p["ylim2"][0] + span2 * (0.80 - 0.60 * (x / x.max()) ** 1.2)
              + span2 * 0.04 * np.cos(x / x.max() * 2.5 * np.pi))
        return x, np.clip(ya, y0, y1), np.clip(yb, p["ylim2"][0], p["ylim2"][1])

    if p.get("level") == "stat":
        # 柱状图的数据就是 params 里定好的，这里只回一条等长的曲线占位，
        # 免得上层调用方要分叉。
        b = p["bar"]
        xs = np.arange(1, b["n"] + 1, dtype=float)
        return xs, np.array(b["values"], float), np.array(b["err"], float)

    # ylim_log 里存的是**真实值**（不是指数），不要再取 10**。
    y0 = float(p["ylim_log"][0])
    y1 = float(p["ylim_log"][1])
    base = np.exp(np.linspace(np.log(y0 * 1.6), np.log(y1 * 0.7), n))
    wob = 1 + 0.05 * np.sin(x / p["xlim"][1] * 6 * np.pi) \
        + 0.02 * rng.standard_normal(n)
    ya = np.clip(base * wob, y0 * 1.02, y1 * 0.98)
    yb = np.clip(ya * (0.55 + 0.10 * np.sin(x / p["xlim"][1] * 3 * np.pi)),
                 y0 * 1.01, y1 * 0.9)
    return x, ya, yb


# ==========================================================================
# 绘制
# ==========================================================================

def render(p, x, ya, yb, inset_png, out_png):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    matplotlib.rcParams["font.family"] = "serif"
    matplotlib.rcParams["font.serif"] = ["Times New Roman", "DejaVu Serif"]
    matplotlib.rcParams["mathtext.fontset"] = "stix"

    fig = plt.figure(figsize=(p["w_in"], p["h_in"]), dpi=p["dpi"])
    fig.patch.set_facecolor("white")

    ca = np.array(p["colors"]["curve_a"]) / 255.0
    cb = np.array(p["colors"]["curve_b"]) / 255.0
    b1 = np.array(p["colors"]["band1"]) / 255.0
    b2 = np.array(p["colors"]["band2"]) / 255.0

    level = p.get("level")

    if level == "stat":
        pn = p["panels"][0]
        ax = fig.add_axes([pn["left"], 1 - pn["top"] - pn["height"],
                           pn["width"], pn["height"]])
        b = p["bar"]
        bxs = np.arange(1, b["n"] + 1, dtype=float)
        ax.bar(bxs, b["values"], width=b["width_frac"], color=ca,
               edgecolor="black", linewidth=0.9, zorder=3)
        # 误差棒：**帽宽用 capsize 控制**，参考侧也照这个画，便于比对
        ax.errorbar(bxs, b["values"], yerr=b["err"], fmt="none",
                    ecolor="black", elinewidth=1.0,
                    capsize=0, capthick=0, zorder=5)
        # 手动画横帽（matplotlib 的 capsize 单位是点，不容易对齐；
        # 自己画两段横线，宽度用 x 数据单位，和复刻侧的 cap_frac 同源）
        for c_, v_, e_ in zip(bxs, b["values"], b["err"]):
            half = b["cap_frac"] * 1.0 / 2.0
            ax.plot([c_ - half, c_ + half], [v_ + e_, v_ + e_],
                    color="black", lw=1.0, zorder=6, solid_capstyle="butt")
            ax.plot([c_ - half, c_ + half], [v_ - e_, v_ - e_],
                    color="black", lw=1.0, zorder=6, solid_capstyle="butt")
        ax.set_xlim(p["xlim"]); ax.set_ylim(p["ylim"])
        ax.tick_params(labelsize=p["fonts"]["tick"], direction="in",
                       width=1.2, length=5)
        ax.set_xlabel("Group [-]", fontsize=p["fonts"]["axis"])
        ax.set_ylabel("Response [a.u.]", fontsize=p["fonts"]["axis"])
        ax.text(0.015, 0.955, "(a)", transform=ax.transAxes,
                fontsize=p["fonts"]["panel"], fontweight="bold", va="top")
        for k, txt in enumerate(p["annotations"]):
            ax.annotate(txt, xy=(0.80, 0.90), xycoords="axes fraction",
                        fontsize=p["fonts"]["legend"])
        fig.savefig(out_png, dpi=p["dpi"], facecolor="white")
        plt.close(fig)
        return

    if level == "multi4":
        for i, pn in enumerate(p["panels"]):
            ax = fig.add_axes([pn["left"], 1 - pn["top"] - pn["height"],
                               pn["width"], pn["height"]])
            ax.plot(x, ya * (0.7 + 0.15 * i), color=ca, lw=1.4, zorder=4)
            ax.plot(x, yb * (0.7 + 0.15 * i), color=cb, lw=1.2, zorder=5)
            ax.set_xlim(p["xlim"])
            ax.set_ylim(p["ylim"])
            ax.tick_params(labelsize=p["fonts"]["tick"], direction="in",
                           width=1.0, length=4)
            ax.set_ylabel("Rate [m/s]", fontsize=p["fonts"]["axis"])
            ax.set_xlabel("Time (min)", fontsize=p["fonts"]["axis"])
            ax.text(0.02, 0.94, "(%s)" % "abcd"[i], transform=ax.transAxes,
                    fontsize=p["fonts"]["panel"], fontweight="bold", va="top")
            if i in p.get("dual_panels", []):
                ax2 = ax.twinx()
                ax2.plot(x, yb * 3.2, color="black", lw=1.0,
                         ls=(0, (5, 3)), zorder=6)
                ax2.set_ylim(p["ylim2"])
                ax2.tick_params(labelsize=p["fonts"]["tick"], direction="in",
                                width=1.0, length=4)
                ax2.set_ylabel("Strain [-]", fontsize=p["fonts"]["axis"])
        fig.savefig(out_png, dpi=p["dpi"], facecolor="white")
        plt.close(fig)
        return

    if level == "mesh":
        pn = p["panels"][0]
        ax = fig.add_axes([pn["left"], 1 - pn["top"] - pn["height"],
                           pn["width"], pn["height"]])
        # 左轴曲线：实线 + 圆点
        ax.plot(x, ya, color=ca, lw=1.6, zorder=4, marker="o",
                markersize=5, markevery=max(1, len(x) // 12),
                markerfacecolor=ca, markeredgecolor=ca)
        # 右轴曲线：**虚线** + 不画点
        ax2 = ax.twinx()
        ax2.plot(x, yb, color=cb, lw=1.4, zorder=5, ls=(0, p["dash"]))
        # 散点：单独一组方块符号（模拟实验点）
        rs = np.random.default_rng(7)
        xs = np.linspace(p["xlim"][1] * 0.05, p["xlim"][1] * 0.95,
                         p["n_scatter"])
        ys = (p["ylim"][0] + (p["ylim"][1] - p["ylim"][0])
              * (0.12 + 0.62 * (xs / p["xlim"][1]) ** 0.8)
              + (p["ylim"][1] - p["ylim"][0]) * 0.05 * rs.standard_normal(len(xs)))
        ax.scatter(xs, np.clip(ys, p["ylim"][0], p["ylim"][1]),
                   marker="s", s=34, facecolors="none",
                   edgecolors=np.array(p["colors"]["curve_a"]) / 255.0,
                   linewidths=1.3, zorder=7)
        ax.set_xlim(p["xlim"]); ax.set_ylim(p["ylim"])
        ax2.set_ylim(p["ylim2"])
        for a_ in (ax, ax2):
            a_.tick_params(labelsize=p["fonts"]["tick"], direction="in",
                           width=1.2, length=5)
        ax.set_xlabel("Cycle [-]", fontsize=p["fonts"]["axis"])
        ax.set_ylabel("Stress [MPa]", fontsize=p["fonts"]["axis"])
        ax2.set_ylabel("Strain [-]x10$^{-3}$", fontsize=p["fonts"]["axis"])
        ax.text(0.012, 0.955, "(a)", transform=ax.transAxes,
                fontsize=p["fonts"]["panel"], fontweight="bold", va="top")
        ax.annotate(p["annotations"][0], xy=(0.30, 0.62),
                    xycoords="axes fraction", fontsize=p["fonts"]["legend"])
        ax.legend(["measured", "fit"], loc="lower right",
                  fontsize=p["fonts"]["legend"], frameon=True,
                  edgecolor="#bebebe")
        fig.savefig(out_png, dpi=p["dpi"], facecolor="white")
        plt.close(fig)
        return

    axes = []
    for i, pn in enumerate(p["panels"]):
        ax = fig.add_axes([pn["left"], 1 - pn["top"] - pn["height"],
                           pn["width"], pn["height"]])
        axes.append(ax)
        easy = level == "easy"
        if not easy:
            # 面板底色带（两块，填到轴底）
            ax.axhspan(p["ylim_log"][0], p["ylim_log"][1] * 0.30,
                       color=b2, zorder=0)
            ax.axhspan(p["ylim_log"][1] * 0.30, p["ylim_log"][1] * 0.62,
                       color=b1, zorder=0)
        # 两条曲线
        ax.plot(x, ya, color=ca, lw=1.6, zorder=4)
        ax.plot(x, yb, color=cb, lw=1.4, zorder=5, label="TC-B")
        if not easy:
            ax.fill_between(x, yb, ya, color=b1, alpha=0.55, zorder=1)

        if not easy:
            ax.set_yscale("log")
        ax.set_xlim(p["xlim"])
        ax.set_ylim(p["ylim_log"] if not easy else p["ylim"])
        ax.tick_params(labelsize=p["fonts"]["tick"], direction="in",
                       width=1.2, length=5)
        if i == len(p["panels"]) - 1:
            ax.set_xlabel("Time (min)", fontsize=p["fonts"]["axis"])
        else:
            ax.set_xticklabels([])
        ax.set_ylabel("Rate [m/s]", fontsize=p["fonts"]["axis"])
        ax.text(0.012, 0.94, "(%s)" % "abc"[i], transform=ax.transAxes,
                fontsize=p["fonts"]["panel"], fontweight="bold",
                va="top")

    # 注释与图例
    a0 = axes[0]
    for k, txt in enumerate(p["annotations"]):
        a0.annotate(txt, xy=(0.42 + 0.2 * k, 0.33 + 0.37 * k),
                    xycoords="axes fraction",
                    fontsize=p["fonts"]["legend"], color="black")
    if level != "easy":
        a0.legend(loc="upper right", fontsize=p["fonts"]["legend"],
                  frameon=True, edgecolor="#bebebe")

    # 位图插图（贴进第一个面板的右上角）
    if inset_png and os.path.isfile(inset_png) and p.get("inset"):
        im = plt.imread(inset_png)
        a0.imshow(im, extent=[p["xlim"][1] * 0.70, p["xlim"][1] * 0.97,
                              p["ylim_log"][1] * 0.55, p["ylim_log"][1] * 0.95],
                  aspect="auto", zorder=8)
        a0.add_patch(Rectangle((p["xlim"][1] * 0.70, p["ylim_log"][1] * 0.55),
                               p["xlim"][1] * 0.27, p["ylim_log"][1] * 0.40,
                               fill=False, edgecolor="black", lw=1.2, zorder=9))

    fig.savefig(out_png, dpi=p["dpi"], facecolor="white")
    plt.close(fig)


def make_inset(path, rng):
    """造一张"照片感"的位图：高熵、有块状结构。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    n = 96
    a = rng.random((n, n, 3)) * 0.4
    # 加一些亮块，让熵更高
    for _ in range(12):
        y, xx = rng.integers(0, n - 20, 2)
        a[y:y + 18, xx:xx + 18] += rng.random((18, 18, 3)) * 0.9
    a = np.clip(a, 0, 1)
    fig = plt.figure(figsize=(1.2, 1.2), dpi=200)
    ax = fig.add_axes([0, 0, 1, 1]); ax.axis("off")
    ax.imshow(a)
    fig.savefig(path, dpi=200)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=20261101)
    ap.add_argument("--level",
                    choices=("hard", "easy", "mesh", "stat", "multi4"),
                    default="hard",
                    help="hard = 3 面板 + log 轴 + 位图 + 图例；"
                         "easy = 单面板 + 线性轴 + 无图例无位图（验 D1 可达性）；"
                         "mesh = 单面板 + 散点 + 虚线 + 双 Y 轴；"
                         "stat = 单面板 + 柱状 + 误差棒；"
                         "multi4 = 4 面板（2x2）+ 右下角双 Y 轴")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    rng = np.random.default_rng(a.seed)

    p = make_params(rng, level=a.level)
    print("难度 =", a.level)
    x, ya, yb = synth_data(p, rng)

    inset = os.path.join(a.out, "inset.png")
    if p.get("inset"):
        make_inset(inset, rng)
    else:
        inset = None
    ref = os.path.join(a.out, "REF_extrapolate.png")
    render(p, x, ya, yb, inset, ref)

    # 数据
    import csv
    with open(os.path.join(a.out, "data.csv"), "w", newline="",
              encoding="utf-8") as f:
        w = csv.writer(f)
        if p.get("level") == "mesh":
            w.writerow(["cycle", "stress_MPa", "strain_e3"])
        else:
            w.writerow(["time_min", "rate_A", "rate_B"])
        for i in range(len(x)):
            w.writerow(["%.5f" % x[i], "%.6f" % ya[i], "%.6f" % yb[i]])

    # ground truth：**不给被测试方**
    gt = dict(params=p, seed=a.seed,
              data=dict(x=[float(v) for v in x[:5]], ya=[float(v) for v in ya[:5]]),
              note="这是测试答案。测完再给人看。")
    with open(os.path.join(a.out, "ground_truth.json"), "w",
              encoding="utf-8") as f:
        json.dump(gt, f, indent=1, ensure_ascii=False)

    print("生成 %s" % ref)
    print("  画布 %d x %d px @ %d dpi" % (p["w_px"], p["h_px"], p["dpi"]))
    _feat = {"stat": "柱状 + 误差棒",
             "multi4": "4 面板（2x2）+ 右下角双 Y 轴",
             "mesh": "散点 + 虚线 + 双 Y 轴",
             "easy": "线性轴 + 两条曲线（对照）",
             "hard": "log 轴 + 两条填充带"}[p.get("level") or "hard"]
    print("  面板 %d 个，%s，%d 个位图插图"
          % (p["n_panel"], _feat, 1 if p.get("inset") else 0))
    print("答案在 ground_truth.json —— **测试期间不要给被测试方看**")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
