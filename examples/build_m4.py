# -*- coding: utf-8 -*-
"""4 面板（2x2）+ 右下角双 Y 轴 的复刻脚本（P10）。

## 这张图在验什么

`hard` 是 3 面板单轴、`mesh` 是 1 面板双轴 —— **组合没测过**。
2x2 布局 + 第 4 格带右轴，是"多面板 + 双轴"的最小完整样本。

## 只用原生刻度，手绘轴标题

刻意**不**走"关掉自动刻度再逐个手绘"那条路：
- 刻度位置已由 `solve_axis_range` 验证过（4 张案例都在用）
- 这张图要验的是**布局与双轴**，不是文字落位

所以：自动刻度保留（Origin 按反解出的范围自己排），
只有 4 个面板标号 + 8 个轴标题用手绘。

## 一个必须注意的顺序

`add_plot` 会把轴范围重置，**`set_axis` 必须在所有 add_plot 之后**。
双轴的第 2 层要用 `mirror_axes` 复制矩形，再把右轴刻度手绘
（右轴没有原生开关，见 known-limits 附录 D）。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# 路径无关：默认用本仓库的 scripts/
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
        description="4 面板 + 双轴的构建脚本。（不接参数；工作目录由环境变量 WORK_DIR 指定，"
                    "run_demo.py 会自动设好）").parse_args()
    raise SystemExit(0)

WORK = os.environ.get("WORK_DIR", HERE)
PROF = json.load(open(os.path.join(WORK, "profile.json"), encoding="utf-8"))
M = PROF["measured"]
AX = {i: json.load(open(os.path.join(WORK, "axis%d.json" % i),
                        encoding="utf-8")) for i in (1, 2, 3, 4)}
AX1 = AX[1]
TICKS_PATH = os.path.join(WORK, "ticks.json")
TICKS = json.load(open(TICKS_PATH, encoding="utf-8")) if os.path.isfile(TICKS_PATH) else None
AX4 = AX[4]

W_PX, H_PX = M["canvas"]["w_px"], M["canvas"]["h_px"]
W_IN, H_IN = M["canvas"]["w_in"], M["canvas"]["h_in"]
PANELS = M["panels"]

XLIM = (AX1["x"]["left_value"], AX1["x"]["right_value"])
YLIM = (AX1["y"]["bottom_value"], AX1["y"]["top_value"])
YLIM2 = (AX4["y2"]["bottom_value"], AX4["y2"]["top_value"])

# 四个面板的曲线**不是同一组数据**。参考图里第 i 个面板画的是
# `ya * s_i`，s_i 递增（曲线一格比一格高）。第一版把同一组数据画了
# 四遍，MAD 直接 8.15、面板覆盖率只有参考的 0.68~0.89。
# 这里不读 ground_truth，而是从参考图反解：取曲线墨迹中心 ->
# `solve_axis_range` 的 a/b 换成数据值 -> 对 data.csv 做最小二乘。
# 实测反解值与真值差 ≤0.004（scales.json 里有原始输出）。
SCALES = json.load(open(os.path.join(WORK, "scales.json"),
                        encoding="utf-8"))["panels"]
# 第 4 面板右轴的黑虚线是**原始 yb** 再乘一个固定倍率（不带面板系数）。
SCALE_R = SCALES[3]["scale_R"]

FS = dict(tick=8.5, axis=10.0, panel=12.0)
CA = (25, 69, 28)
CB = (157, 204, 150)
DASH = (0, 0, 0)

PNG = os.path.join(WORK, "Fig_M4_Origin_600dpi.png")


def find_title_blocks(panel):
    """从一个面板的近邻区域里取出它的 y 轴标题块与 x 轴标题块。

    y 标题是竖排（rotate=90），在面板左侧 x[340,460]；
    x 标题是横排，在面板下方约 124px 处、高 ~74px。
    两个判据都写死在这里而不是靠"最近块"——2x2 布局里
    相邻面板的标题距离和自己的一样近，靠距离会选错。
    """
    lines = M["text"]["lines"]
    # **必须相对面板找，不能写死绝对 x**。2x2 布局里第 2/4 列的标题在
    # x≈3180，写死 x∈[330,470] 只会匹配到第 1/3 列，于是第 2/4 列
    # 面板的标题被画到第 1/3 列的位置上（叠字），而自己那边空着。
    # 实测：文字完整度报"缺 28 块"，正好是 2 个面板 × 14 个字形块。
    # 刻度数字（x[473,538]）也在"面板左侧"这个区间里，必须用 right
    # 卡掉：标题块 right≤433，刻度块 right≥473。只按 left 过滤时
    # min(top) 会取到刻度块的 459，标题整体上移到 y=463（实测）。
    yl = [b for b in lines
          if b["right"] <= panel["left"] - 100
          and panel["left"] - 300 <= b["left"]
          and panel["top"] - 30 <= b["top"] <= panel["bottom"] + 30]
    # x 标题**不加行高判据**。参考图的 "Time (min)" 被切成 h=58 和
    # h=74 两块，按 h=74 过滤只匹配到后半截，标题整体右移 195px
    # （实测 OUT x[1719,2092] vs REF x[1524,1896]）。
    # 刻度块 top=2101 已被 bottom+90=2164 排除，不会混进来。
    xl = [b for b in lines
          if panel["bottom"] + 90 <= b["top"] <= panel["bottom"] + 170
          and panel["left"] - 40 <= b["left"] <= panel["right"] + 40]
    def box(bs):
        if not bs:
            return None
        return (min(b["left"] for b in bs), min(b["top"] for b in bs))
    return box(yl), box(xl)


def panel_label_block(panel):
    """面板标号 (a)：面板内左上角、高 ~87px 的那串。"""
    lines = M["text"]["lines"]
    bs = [b for b in lines
          if abs(b["h"] - 87) <= 3
          and panel["left"] <= b["left"] <= panel["left"] + 200
          and panel["top"] <= b["top"] <= panel["top"] + 260]
    if not bs:
        return None
    return (min(b["left"] for b in bs), min(b["top"] for b in bs))


def main():
    E.kill_origin()
    op = E.start(show=False)
    env = K.Env()

    rows = list(csv.DictReader(open(os.path.join(WORK, "data.csv"),
                                    encoding="utf-8")))
    xs = [float(r["time_min"]) for r in rows]
    ya = [float(r["rate_A"]) for r in rows]
    yb = [float(r["rate_B"]) for r in rows]
    print("   数据 %d 点，%s ..." % (len(xs), [round(v, 1) for v in ya[:4]]))

    gp = op.new_graph("FigM4")
    E.set_page(op, gp, W_IN, H_IN)
    gp.activate()

    # 4 个面板 = 4 个图层
    layers = [gp[0]]
    for _ in range(3):
        layers.append(gp.add_layer())
    names = [gp[k].name for k in range(int(op.lt_float("page.nlayers")))]
    # gp.add_layer() 的返回顺序 ≠ gp[k] 索引，必须按名字查
    idx = [names.index(l.name) + 1 for l in layers]

    for i, pn in enumerate(PANELS):
        gl = gp[idx[i] - 1]
        P.set_axis(op, gl,
                   left=pn["left"] / W_PX * 100,
                   top=pn["top"] / H_PX * 100,
                   width=(pn["right"] - pn["left"]) / W_PX * 100,
                   height=(pn["bottom"] - pn["top"]) / H_PX * 100,
                   xlim=XLIM, ylim=YLIM)
        op.lt_exec("win -a %s; layer -s %d;"
                   "layer.x.thickness=0.98;layer.y.thickness=0.98;"
                   % (gp.name, idx[i]))

    wb = op.new_book()
    ws = wb[0]
    ws.from_list(0, xs, lname="t")
    # 每面板独立的列：ya*s_i / yb*s_i（i = 0..3）
    for i, s in enumerate(SCALES):
        ws.from_list(1 + 2 * i, [v * s["scale_A"] for v in ya],
                     lname="rateA%d" % i)
        ws.from_list(2 + 2 * i, [v * s["scale_B"] for v in yb],
                     lname="rateB%d" % i)
    # 右轴量纲：参考图第 4 面板的虚线在 0..140 上，左轴数据只有 0..37，
    # 比值由参考图反解（中位数 3.2126，p25..p75 = 3.18..3.25）。
    ws.from_list(9, [v * SCALE_R for v in yb], lname="rateR")
    op.lt_exec("win -a %s; wks.col1.axis=4;" % wb.name)
    for c in range(2, 10):
        op.lt_exec("win -a %s; wks.col%d.axis=1;" % (wb.name, c))

    # ---- 每个面板两条曲线（各用自己的缩放）----
    for i in range(4):
        gl = gp[idx[i] - 1]
        op.lt_exec("win -a %s; layer -s %d;" % (gp.name, idx[i]))
        p1 = P.add_plot(gl, ws, "t", "rateA%d" % i, kind="y")
        P.set_style(op, p1, color=CA, lw=1.3, layer=gl, symbol=0)
        p2 = P.add_plot(gl, ws, "t", "rateB%d" % i, kind="y")
        P.set_style(op, p2, color=CB, lw=1.1, layer=gl, symbol=0)
        P.set_axis(op, gl, xlim=XLIM, ylim=YLIM)
        # 参考图（matplotlib）只有主刻度。Origin 默认带次刻度，
        # 实测 `minorticks=0` 是唯一能关掉它且保住标签的写法
        # （探针：关后 ticks=7 labels=7，与参考一致；`layer.y.minor=0`
        #   等 20 个候选全部零变化）。
        op.lt_exec("win -a %s; layer -s %d;"
                   "layer.y.minorticks=0;layer.x.minorticks=0;"
                   % (gp.name, idx[i]))

    # ---- 第 4 面板的右轴：第 5 个图层，镜像矩形 ----
    l2 = gp.add_layer()
    names = [gp[k].name for k in range(int(op.lt_float("page.nlayers")))]
    idx5 = names.index(l2.name) + 1
    pn4 = PANELS[3]
    P.mirror_axes(op, gp, idx[3], idx5, xlim=XLIM, ylim=YLIM2)
    op.lt_exec("win -a %s; layer -s %d;" % (gp.name, idx5))
    p3 = P.add_plot(gp[idx5 - 1], ws, "t", "rateR", kind="y")
    P.set_style(op, p3, color=DASH, lw=0.9, dash=2, layer=gp[idx5 - 1],
                symbol=0)
    P.set_axis(op, gp[idx5 - 1], xlim=XLIM, ylim=YLIM2)
    op.lt_exec("win -a %s; layer -s %d;"
               "layer.y.minorticks=0;layer.x.minorticks=0;"
               % (gp.name, idx5))

    # ---- 关掉全部自动标题 + 自动刻度（改为全部手绘）----
    # 不关的话有两组问题，实测都会出现：
    #   (a) 列名会变成轴标题（`rateA` / `t`）画进面板里；
    #   (b) 右轴图层的 Y 轴默认在**左边**，和左轴刻度叠成两套数字
    #       （右轴没有原生开关可挪，见 known-limits 附录 D）。
    for k in range(int(op.lt_float("page.nlayers"))):
        try:
            P.delete_auto_titles(op, gp[k])
        except Exception:
            pass
        # 原生图例会画出列名（rateA / rateB），参考图里没有
        op.lt_exec("win -a %s; layer -s %d; label -r Legend;"
                   % (gp.name, k + 1))

    # ---- 文字：覆盖层（最后一个图层，画在最上面）----
    ovl = gp.add_layer()
    names = [gp[k].name for k in range(int(op.lt_float("page.nlayers")))]
    idx6 = names.index(ovl.name) + 1
    op.lt_exec("win -a %s; layer -s %d;" % (gp.name, idx6))
    ax = P.make_bare(op, ovl)
    # **再来一遍**：`make_bare` 改图层矩形后 Origin 会把 showlabels 重新打开，
    # 于是原生刻度标签和手绘的那套叠成两列（实测右移约 15px）。
    # 必须在 make_bare 之后、画字之前再关一次。
    for k in range(idx6):
        _g = P.delete_auto_titles(op, gp[k])
        print("   layer %d (%s): 关闭 %s" % (k + 1, gp[k].name, _g))
    op.lt_exec("win -a %s; layer -s %d;" % (gp.name, idx6))

    n_txt = 0
    # 刻度线：每个面板都要先关原生刻度（按层），再按量测自绘
    if TICKS:
        yt = TICKS["y"]
        for k in range(idx6):
            op.lt_exec("win -a %s; layer -s %d;" % (gp.name, k + 1))
            P.suppress_axis_ticks(op, "xy")
        for i, pn in enumerate(PANELS):
            a = AX[i + 1]
            pos = [round((b["top"] + b["bottom"]) / 2.0, 1) for b in a["y"]["blocks"]]
            P.draw_ticks(op, ovl, ax, (W_PX, H_PX), "y", (pn["left"], 0), pos,
                         yt["length_px"], yt["direction"],
                         width_px=yt.get("spine_px", 5), env=env,
                         prefix="tkY%d" % i, start_offset_px=yt.get("spine_px", 0))
            xt = TICKS["x"]
            if xt["count"]:
                posx = [round((b["left"] + b["right"]) / 2.0, 1) for b in a["x"]["blocks"]]
                P.draw_ticks(op, ovl, ax, (W_PX, H_PX), "x", (pn["bottom"], 0), posx,
                             xt["length_px"], xt["direction"],
                             width_px=xt.get("spine_px", 5), env=env,
                             prefix="tkX%d" % i, start_offset_px=xt.get("spine_px", 0))
        op.lt_exec("win -a %s; layer -s %d;" % (gp.name, idx6))

    # 逐面板画刻度数字（位置来自该面板自己的 axis{N}.json blocks）
    for i, pn in enumerate(PANELS):
        a = AX[i + 1]
        P.draw_tick_labels(op, ovl, ax, list(reversed(a["y"]["blocks"])),
                           ["%g" % v for v in (0, 5, 10, 15, 20, 25, 30, 35)],
                           FS["tick"], env, (W_PX, H_PX),
                           prefix="ty%d" % i, halign="right")
        P.draw_tick_labels(op, ovl, ax, a["x"]["blocks"],
                           ["%d" % v for v in (0, 10, 20, 30, 40, 50, 60, 70)],
                           FS["tick"], env, (W_PX, H_PX),
                           prefix="tx%d" % i, halign="center")
    # 第 4 面板右轴刻度（画在右侧，halign=left）
    P.draw_tick_labels(op, ovl, ax,
                       list(reversed(AX4["y2"]["blocks"])),
                       ["%d" % v for v in (0, 20, 40, 60, 80, 100, 120, 140)],
                       FS["tick"], env, (W_PX, H_PX),
                       prefix="tr4", halign="left")

    for i, pn in enumerate(PANELS):
        yb_blk, xb_blk = find_title_blocks(pn)
        if yb_blk:
            P.dtext(op, ovl, ax, "yt%d" % i, "Rate [m/s]",
                    (int(yb_blk[0]), int(yb_blk[1])), FS["axis"], env,
                    rotate=90, page_px=(W_PX, H_PX))
            n_txt += 1
        if xb_blk:
            P.dtext(op, ovl, ax, "xt%d" % i, "Time (min)",
                    (int(xb_blk[0]), int(xb_blk[1])), FS["axis"], env,
                    page_px=(W_PX, H_PX))
            n_txt += 1
        lb = panel_label_block(pn)
        if lb:
            P.dtext(op, ovl, ax, "pl%d" % i, "(%s)" % "abcd"[i],
                    (int(lb[0]), int(lb[1])), FS["panel"], env,
                    bold=True, page_px=(W_PX, H_PX))
            n_txt += 1
    # 右轴标题：下界用面板相对量（top+600），不能写死 3200 ——
    # 参考里第一块 top=3197 被 3200 卡掉，标题整体下移 29px（实测）。
    st = [b for b in M["text"]["lines"]
          if b["left"] > pn4["right"] + 120
          and pn4["top"] + 600 <= b["top"] <= pn4["bottom"]]
    if st:
        P.dtext(op, ovl, ax, "y2t", "Strain [-]",
                (min(b["left"] for b in st), min(b["top"] for b in st)),
                FS["axis"], env, rotate=90, page_px=(W_PX, H_PX))
        n_txt += 1
    print("   文字 %d 条" % n_txt)

    E.shot(gp, PNG, W_PX, H_PX)
    print("exported", PNG)
    op.save(os.path.join(WORK, "Fig_M4_Origin.opju"))
    try:
        gp.save_fig(os.path.join(WORK, "Fig_M4_Origin.pdf"), type="pdf")
        print("saved pdf")
    except Exception as e:
        print("   !! pdf:", str(e)[:70])
    return gp


if __name__ == "__main__":
    main()
