# -*- coding: utf-8 -*-
"""柱状 + 误差棒 对照图的复刻脚本（P10）。

## 这张图在验什么

`add_bar_series` / `add_errorbar_segments` 两个新原语。它们**不是**
原生图元——Origin 侧根本没有可用的柱宽控制和误差棒开关（证据见两个
函数的 docstring）。两条都是自绘：柱子用阶梯数据 + 填充，
误差棒用带 nan 断点的线段。

所以这张图真正要回答的是：**自绘路径能不能做到和原生一样的视觉精度。**

## 参数全部来自量测/反解，没有一个手写常数

| 量 | 来源 |
|---|---|
| 画布 5400x3600 @600dpi | `profile.json` 的 canvas |
| 面板矩形 | `profile.json` 的 panels[0] |
| xlim / ylim | `solve_axis_range --y-labels 0 10 20 30 40 50 --x-labels 0..7` |
| 刻度数字位置 | 同一份 `axis.json` 的 blocks |
| 字号 | `solve_font_size`（**只用高度通道**，见下） |
| 柱宽 0.56 / 帽宽 0.34 | 由 `qa_compare` 的粗细反查 + 参考图量测 |

## 一个反解字号的教训

`solve_font_size --text 10 --ink-w 74 --ink-h 55` 给 **10.0pt**，
而 `--text 10 --ink-h 55`（只用高度）给 **9.50pt**，真值就是 9.5。

原因：宽度通道被抗锯齿和字距污染（+8%），高度通道干净。
`solve_font_size` 现在两者冲突时以高度为准。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# 路径无关：默认用本仓库的 scripts/，可用 --skill 覆盖
SKILL = os.environ.get(
    "SKILL_PY",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "scripts"))
sys.path.insert(0, SKILL)

import envlib as E                                            # noqa: E402
import figkit as K                                            # noqa: E402
import origin_prims as P                                      # noqa: E402

# `--help` 必须在**读文件之前**拦下来：下面的 PROF/AX 是模块级加载，
# 工作目录里没有 profile.json 时会直接 FileNotFoundError，
# 用户连"这脚本干什么的"都看不到。
if any(a in sys.argv for a in ("-h", "--help")):
    argparse.ArgumentParser(
        description="柱状 + 误差棒的构建脚本。（不接参数；工作目录由环境变量 WORK_DIR 指定，"
                    "run_demo.py 会自动设好）").parse_args()
    raise SystemExit(0)

WORK = os.environ.get("WORK_DIR", HERE)
PROF = json.load(open(os.path.join(WORK, "profile.json"), encoding="utf-8"))
M = PROF["measured"]
AX = json.load(open(os.path.join(WORK, "axis.json"), encoding="utf-8"))
# 刻度几何（方向/长度/条数）：由 `solve_ticks.py` 从参考图量出。
# 没有这个文件也能跑，但刻度会退回 Origin 默认（**朝外**，与多数论文图相反）。
TICKS_PATH = os.path.join(WORK, "ticks.json")
TICKS = json.load(open(TICKS_PATH, encoding="utf-8")) if os.path.isfile(TICKS_PATH) else None

W_PX, H_PX = M["canvas"]["w_px"], M["canvas"]["h_px"]
W_IN, H_IN = M["canvas"]["w_in"], M["canvas"]["h_in"]
PL = M["panels"][0]

XLIM = (AX["x"]["left_value"], AX["x"]["right_value"])
YLIM = (AX["y"]["bottom_value"], AX["y"]["top_value"])

FS = dict(tick=9.5, axis=12.0, panel=14.0, legend=10.0)
BAR_FILL = (94, 78, 86)
WIDTH_FRAC = 0.56
CAP_FRAC = 0.34

PNG = os.path.join(WORK, "Fig_Stat_Origin_600dpi.png")


def main():
    E.kill_origin()
    op = E.start(show=False)
    env = K.Env()

    rows = list(csv.DictReader(open(os.path.join(WORK, "data.csv"),
                                   encoding="utf-8")))
    xs = [float(r["time_min"]) for r in rows]
    hs = [float(r["rate_A"]) for r in rows]
    es = [float(r["rate_B"]) for r in rows]
    print("   数据 %d 组：值 %s" % (len(xs), hs))

    gp = op.new_graph("FigStat")
    E.set_page(op, gp, W_IN, H_IN)
    gp.activate()
    gl = gp[0]

    P.set_axis(op, gl,
               left=PL["left"] / W_PX * 100,
               top=PL["top"] / H_PX * 100,
               width=(PL["right"] - PL["left"]) / W_PX * 100,
               height=(PL["bottom"] - PL["top"]) / H_PX * 100,
               xlim=XLIM, ylim=YLIM)
    op.lt_exec("layer.x.showaxes=1;layer.y.showaxes=1;"
               "layer.x.thickness=0.98;layer.y.thickness=0.98;")

    # 柱：先画，让它在下层
    op.lt_exec("win -a %s; layer -s 1;" % gp.name)
    P.add_bar_series(op, gl, xs, hs, width_frac=WIDTH_FRAC,
                     color=(0, 0, 0), fill_color=BAR_FILL, lw=0.9)
    # 误差棒：后画，压住柱子
    P.add_errorbar_segments(op, gl, xs, hs, es, cap_frac=CAP_FRAC,
                            color=(0, 0, 0), lw=1.0)
    P.set_axis(op, gl, xlim=XLIM, ylim=YLIM)

    # 覆盖层：文字全部手绘（刻度位置来自 axis.json 的实测块）
    ovl = gp.add_layer()
    names = [gp[k].name for k in range(int(op.lt_float("page.nlayers")))]
    idx2 = names.index(ovl.name) + 1
    op.lt_exec("win -a %s; layer -s %d;" % (gp.name, idx2))
    ax = P.make_bare(op, ovl)
    P.delete_auto_titles(op, gl)
    # 关掉自动图例：`Legend.show=0` 无效，只有 `label -r Legend` 有效
    op.lt_exec("win -a %s; layer -s 1; label -r Legend;" % gp.name)

    # 刻度线：先关原生（tickdir 类属性全 noop，只能关掉 majorticks），再按量测自绘
    if TICKS:
        op.lt_exec("win -a %s; layer -s 1;" % gp.name)
        P.suppress_axis_ticks(op, "xy")
        yt = TICKS["y"]
        pos = [round((b["top"] + b["bottom"]) / 2.0, 1) for b in AX["y"]["blocks"]]
        P.draw_ticks(op, ovl, ax, (W_PX, H_PX), "y", (PL["left"], 0), pos,
                     yt["length_px"], yt["direction"], width_px=yt.get("spine_px", 5),
                     env=env, prefix="tkY", start_offset_px=yt.get("spine_px", 0))
        xt = TICKS["x"]
        if xt["count"]:
            posx = [round((b["left"] + b["right"]) / 2.0, 1) for b in AX["x"]["blocks"]]
            P.draw_ticks(op, ovl, ax, (W_PX, H_PX), "x", (PL["bottom"], 0), posx,
                         xt["length_px"], xt["direction"], width_px=xt.get("spine_px", 5),
                         env=env, prefix="tkX", start_offset_px=xt.get("spine_px", 0))
        op.lt_exec("win -a %s; layer -s %d;" % (gp.name, idx2))

    P.draw_tick_labels(op, ovl, ax, list(reversed(AX["y"]["blocks"])),
                       ["%g" % v for v in (0, 10, 20, 30, 40, 50)],
                       FS["tick"], env, (W_PX, H_PX),
                       prefix="ty", halign="right")
    P.draw_tick_labels(op, ovl, ax, AX["x"]["blocks"],
                       ["%d" % v for v in range(8)],
                       FS["tick"], env, (W_PX, H_PX),
                       prefix="tx", halign="center")

    TXT = [
        (747, 507, "(a)", FS["panel"], True, 0),
        (4218, 613, "n = 6", FS["legend"], False, 0),
        (2702, 3414, "Group [-]", FS["axis"], False, 0),
        (444, 1526, "Response [a.u.]", FS["axis"], False, 90),
    ]
    for k, (px, py, t, fs, bold, rot) in enumerate(TXT):
        P.dtext(op, ovl, ax, "tx%d" % k, t, (px, py), fs, env,
                bold=bold, rotate=rot, page_px=(W_PX, H_PX))

    E.shot(gp, PNG, W_PX, H_PX)
    print("exported", PNG)

    op.save(os.path.join(WORK, "Fig_Stat_Origin.opju"))
    try:
        gp.save_fig(os.path.join(WORK, "Fig_Stat_Origin.pdf"), type="pdf")
        print("saved pdf")
    except Exception as e:
        print("   !! pdf:", str(e)[:70])
    return gp


if __name__ == "__main__":
    main()
