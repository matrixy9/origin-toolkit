# -*- coding: utf-8 -*-
"""selftest_prims.py —— `origin_prims` 的集成验收（需要活的 Origin）。

单测"返回值不为 None"没有意义：颜色写错、层序写错、坐标写错都**不会报错**，
只会让画面悄悄变样。所以这里搭三张互不干扰的页面，用像素量测反查。

## 一个必须写死的前提

`layer.x.show / showaxes / ticks / axis` **都无法关掉轴线**（实测：全部置 0
后仍有 130k+ 黑像素，那些就是轴线与刻度）。唯一可靠的做法是把图层扩到
页面外（`left=-3,top=-3,width=106,height=106`），让框线落到画布外。
所以凡是要"干净底"的页面，都必须用 `K.overlay_axes()` 的矩形。

早期版本把这些属性都写了、页面却仍然带框，导致后续每项量测都被框线污染
（轴粗量成 31px、填充框量成整页、图片框量成整页）。这一条是整轮调试的根因。

## 验收项

    page A  轴框粗细 / 色带填充范围 / 曲线不被色带盖住
    page B  文字墨迹落位（常规 / 粗体 / 纯数字 / 旋转 90°）
    page C  图片中心与尺寸
"""
from __future__ import annotations

import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import envlib as E                                            # noqa: E402
import figkit as K                                            # noqa: E402
import origin_prims as P                                      # noqa: E402

TOL_PX = 2.0
PW, PH = 6.0, 4.0


def _sheet(op, lname, cols, names=None):
    """建一张工作表。`names` 给列短名（可选）。

    **不要用 A/B 这类单字母名**：它们是 Origin 保留名，设轴范围后曲线会被
    静默重绑定（见 origin_prims.add_plot 的说明）。所以需要引用列名的
    测试都显式给 `names`。
    """
    wb = op.new_book("w", lname=lname, hidden=True)
    sh = wb[0]
    sh.from_list2(cols, 0, 0)
    if names:
        for j, nm in enumerate(names):
            sh.set_label(j, nm)
    sh.cols_axis("X" + "Y" * (len(cols) - 1))
    return sh


def _dark_px(a, thr=60):
    return int((a.max(axis=2) < thr).sum())


def main():
    env = K.Env()
    w_px, h_px = env.page_from_size(PW, PH)
    print("页面 %.2f x %.2f in -> %d x %d px  (%.1f dpi)"
          % (PW, PH, w_px, h_px, env.dpi))

    E.kill_origin()
    op = E.start(show=False)
    op.new()
    fails = []

    def chk(name, ok, note):
        print("  %s %-20s %s" % ("ok  " if ok else "FAIL", name, note))
        if not ok:
            fails.append(name)

    xs = [round(v, 4) for v in np.linspace(0, 10, 21)]
    ys = [round(2.0 + float(np.sin(v / 2.0)), 4) for v in xs]
    sh_curve = _sheet(op, "STc", [xs, ys])
    sh_band = _sheet(op, "STb", [[0, 10], [5.5, 5.5]])

    # ==================================================================
    # page A：一个带轴框的面板 + 色带 + 曲线
    # ==================================================================
    gpA = op.new_graph("ST_A")
    E.set_page(op, gpA, PW, PH)
    gpA.activate()
    glA = gpA[0]
    axA = K.Axes(left=12.0, top=14.0, width=36.0, height=56.0,
                 xlim=(0, 10), ylim=(0, 10))
    op.lt_exec("layer.left=%g;layer.top=%g;layer.width=%g;layer.height=%g;"
               % (axA.left, axA.top, axA.width, axA.height))
    op.lt_exec("layer.x.type=0;layer.x.from=0;layer.x.to=10;"
               "layer.y.type=0;layer.y.from=0;layer.y.to=10;")
    op.lt_exec("layer.x.thickness=1.5;layer.y.thickness=1.5;")
    P.delete_auto_titles(op, glA)

    pb = P.add_plot(glA, sh_band, colx=0, coly=1, kind="y")
    P.set_style(op, pb, color=(150, 190, 230), fill=True, fill_to=0,
                fill_color=(150, 190, 230))
    pc = P.add_plot(glA, sh_curve, colx=0, coly=1, kind="y")
    P.set_style(op, pc, color=(200, 40, 40), lw=1.4, symbol=7, size=6)
    aA = E.shot(gpA, os.path.join(HERE, "_stA.png"), w_px)

    # --- A1 轴框粗细。
    # 坑：不能随便取一行。面板顶部附近有刻度标签（数字），量到的是
    # "数字笔画宽度"（实测 27~31px），与线宽无关。必须取**面板内部、
    # 远离刻度标签**的行，且只认贴着面板左边界的那一段。
    want = 1.5 * env.dpi / 72.0
    thick = None
    for frac in (0.75, 0.70, 0.65, 0.60):
        yy = int((axA.top + axA.height * frac) / 100.0 * h_px)
        row = aA[yy].max(axis=1) < 120
        segs = [(s0, ln) for s0, ln in E.runs_1d(row)
                if abs(s0 - axA.left / 100.0 * w_px) < 30 and ln < 40]
        if segs:
            thick = min(ln for _, ln in segs)
            break
    chk("axis_thickness", thick is not None and abs(thick - want) <= 3.0,
        "量得 %s px，期望 %.1f px（取面板内部、避开刻度标签的行）"
        % (thick, want))

    # --- A2 色带：`-pfv 0` 从曲线往下填到轴底。
    # 坑：全图 bbox 会把**左右两端的刻度/标签**算进来（实测 y 变成
    # 290..1851，而不是真实填充的 940..1675）。必须只取面板中间的列。
    mfill = K.color_mask(aA, (150, 190, 230), tol=25)
    mid_col = int((axA.left + axA.width / 2.0) / 100.0 * w_px)
    colhit = np.nonzero(mfill[:, mid_col])[0]
    b = None if not len(colhit) else (0, int(colhit.min()), 0, int(colhit.max()),
                                     int(len(colhit)))
    # data y=5.5 -> 页面；data y=0 -> 轴底
    y_band_top = int((axA.top + (1 - 5.5 / 10.0) * axA.height) / 100.0 * h_px)
    y_axis_bot = int((axA.top + (1 - 0.0 / 10.0) * axA.height) / 100.0 * h_px)
    if b is None:
        chk("fill_band", False, "没量到填充色")
    else:
        chk("fill_band",
            abs(b[1] - y_band_top) <= 6 and abs(b[3] - y_axis_bot) <= 8,
            "填充框 y=%d..%d，期望 %d..%d"
            % (b[1], b[3], y_band_top, y_axis_bot))

    # --- A3 曲线在色带之上（若被盖住，红色像素会骤降）
    nred = int(K.color_mask(aA, (200, 40, 40), tol=45).sum())
    chk("curve_on_top", nred > 1500, "红色像素 %d" % nred)

    # ==================================================================
    # page B：文字（干净页 = 图层扩到页面外，让轴线落到画布外）
    # ==================================================================
    gpB = op.new_graph("ST_B")
    E.set_page(op, gpB, PW, PH)
    gpB.activate()
    glB = gpB[0]
    axB = P.make_bare(op, glB)
    bgB = E.shot(gpB, os.path.join(HERE, "_stB0.png"), w_px)
    dark_bg = _dark_px(bgB)
    chk("clean_page", dark_bg < 200,
        "空页黑像素 %d（>200 说明轴框没被扩出画布，后续量测都会被污染）"
        % dark_bg)

    cases = [
        ("t_reg", "Time (min)", 11, False, 0, (int(w_px * 0.12), int(h_px * 0.10))),
        ("t_bold", "Fig. 3", 16, True, 0, (int(w_px * 0.12), int(h_px * 0.28))),
        ("t_bold2", "(a)", 15, True, 0, (int(w_px * 0.12), int(h_px * 0.62))),
        ("t_num", "100", 12, False, 0, (int(w_px * 0.12), int(h_px * 0.48))),
        ("t_rot", "Temperature", 13, False, 90, (int(w_px * 0.62), int(h_px * 0.40))),
    ]
    for name, txt, fs, bold, rot, tgt in cases:
        P.dtext(op, glB, axB, name, txt, tgt, fs, env, bold=bold,
                rotate=rot, page_px=(w_px, h_px))
    curB = E.shot(gpB, os.path.join(HERE, "_stB1.png"), w_px)

    for name, txt, fs, bold, rot, tgt in cases:
        if P.find_obj(glB, name) is None:
            chk("text_" + name, False, "对象不存在")
            continue
        op.lt_exec("%s.show = 0;" % name)
        without = E.shot(gpB, os.path.join(HERE, "_stB2.png"), w_px)
        op.lt_exec("%s.show = 1;" % name)
        bb = K.bbox(E.diff_mask(curB, without, 30))
        if bb is None:
            chk("text_" + name, False, "隐藏前后无差异（文字没渲染）")
            continue
        # 统一按**墨迹左上角**验收：模型（anchor_for_ink）承诺的就是这个，
        # 旋转也已经在模型里换算过，这里不再换中心，否则会引入 21px 的
        # 假偏差（踩过）。
        dx, dy = bb[0] - tgt[0], bb[1] - tgt[1]
        chk("text_" + name, abs(dx) <= TOL_PX and abs(dy) <= TOL_PX,
            "dx=%+.1f dy=%+.1f px  (%r)" % (dx, dy, txt))

    # ==================================================================
    # page C：图片（同样用干净页，否则整页轴框会被当成图片）
    # ==================================================================
    gpC = op.new_graph("ST_C")
    E.set_page(op, gpC, PW, PH)
    gpC.activate()
    glC = gpC[0]
    axC = P.make_bare(op, glC)
    op.lt_exec("layer.x.type=0;layer.x.from=0;layer.x.to=10;"
               "layer.y.type=0;layer.y.from=0;layer.y.to=10;")
    axC = K.Axes(left=axC.left, top=axC.top, width=axC.width, height=axC.height,
                 xlim=(0, 10), ylim=(0, 10))

    png = os.path.join(HERE, "_st_img.png")
    K.save_marker(png, (60, 60, 60), "o", size=64)
    ix, iy, isz = 5.0, 6.0, 1.6
    P.dimage(op, glC, "badge", png, ix, iy, isz, isz)
    aC = E.shot(gpC, os.path.join(HERE, "_stC.png"), w_px)

    # 只认"图片所在小区域"，避免任何背景元素混进来
    ex, ey = axC.data_to_page(ix, iy)
    ex, ey = ex / 100.0 * w_px, ey / 100.0 * h_px
    exw = isz / 10.0 * axC.width / 100.0 * w_px
    reg = (max(0, int(ex - exw)), max(0, int(ey - exw)),
           min(w_px, int(ex + exw)), min(h_px, int(ey + exw)))
    sub = aC[reg[1]:reg[3], reg[0]:reg[2]]
    bb = K.bbox(K.color_mask(sub, (60, 60, 60), tol=30))
    if bb is None:
        chk("image_place", False, "图片区域里没量到墨迹")
    else:
        cx = bb[0] + reg[0] + (bb[2] - bb[0]) / 2.0
        cy = bb[1] + reg[1] + (bb[3] - bb[1]) / 2.0
        chk("image_place",
            abs(cx - ex) <= TOL_PX + 1 and abs(cy - ey) <= TOL_PX + 1,
            "中心偏差 (%+.1f, %+.1f) px；尺寸 %dx%d，期望 %.0f"
            % (cx - ex, cy - ey, bb[2] - bb[0] + 1, bb[3] - bb[1] + 1, exw))

    inv = P.inventory(glC)
    chk("inventory", "badge" in inv["names"],
        "%d 个对象：%s" % (inv["total"], inv["names"]))

    # --- A4 刻度标签必须能被关掉。
    # `delete_auto_titles` 原先只用 `label -r` 删 XB/XT/YL/YR 四个**标题**，
    # 但**刻度数字不是图对象**，删不掉。自绘刻度时就变成两套数字，
    # 表现为"每个刻度旁多出一个 0"（P6 对照图实测，MAD 被拉到 6.07）。
    # 正确写法是 `layer.<axis>.showlabels=0`。
    gpD = op.new_graph("ST_D")
    E.set_page(op, gpD, PW, PH)
    gpD.activate()
    glD = gpD[0]
    shD = _sheet(op, "STe", [[0, 10], [0, 500]])
    pd = P.add_plot(glD, shD, colx=0, coly=1, kind="y")
    P.set_style(op, pd, color=(0, 0, 0), lw=1.0, layer=glD, symbol=0)
    P.set_axis(op, glD, xlim=(0, 10), ylim=(0, 500))
    n0 = _dark_px(E.shot(gpD, os.path.join(HERE, "_stD0.png"), w_px))
    P.delete_auto_titles(op, glD)
    n1 = _dark_px(E.shot(gpD, os.path.join(HERE, "_stD1.png"), w_px))
    chk("tick_labels_off", n1 < n0 * 0.85,
        "关标签前后非白像素 %d -> %d（应显著下降）" % (n0, n1))

    # --- E：列名用保留单字母名时，**必须给出警告**
    # P8 实测：列名 ("X","A") 的图，add_plot 后看着正常，一旦 set_axis
    # 设范围，曲线被静默重绑定成 y=x（Y 轴标题退回 "X"）。全程无报错。
    # 这个断言守住"至少有人被提醒过"。
    import warnings as _w
    gpE = op.new_graph("ST_E")
    E.set_page(op, gpE, PW, PH)
    gpE.activate()
    shE = _sheet(op, "STe", [[0, 10], [5, 9]])
    with _w.catch_warnings(record=True) as caught:
        _w.simplefilter("always")
        P.add_plot(gpE[0], shE, "X", "A", kind="y")
    chk("reserved_colname", len(caught) >= 1,
        "列名 X/A 应触发警告，实际捕获 %d 条" % len(caught))

    # --- F：误差棒（线段法）——竖线必须落在每个点的上下方
    gpF = op.new_graph("ST_F")
    E.set_page(op, gpF, PW, PH)
    gpF.activate()
    op.lt_exec("layer.left=12;layer.top=14;layer.width=78;layer.height=76;"
               "layer.x.type=0;layer.x.from=0;layer.x.to=6;"
               "layer.y.type=0;layer.y.from=0;layer.y.to=10;")
    P.delete_auto_titles(op, gpF[0])
    fxs = [1, 2, 3, 4, 5]
    fys = [5, 5, 5, 5, 5]
    fes = [1.0] * 5
    shF = _sheet(op, "STf", [fxs, fys], names=["ebt", "ebv"])
    op.lt_exec("win -a %s; layer -s 1;" % gpF.name)
    pf = P.add_plot(gpF[0], shF, "ebt", "ebv", kind="s")
    P.set_style(op, pf, color=(0, 0, 0), lw=0, layer=gpF[0], symbol=2, size=5)
    P.set_axis(op, gpF[0], xlim=(0, 6), ylim=(0, 10))
    P.add_errorbar_segments(op, gpF[0], fxs, fys, fes,
                            cap_frac=0.32, color=(200, 0, 0), lw=1.2)
    P.set_axis(op, gpF[0], xlim=(0, 6), ylim=(0, 10))
    aF = E.shot(gpF, os.path.join(HERE, "_stF.png"), int(PW * 600))
    red = (aF.max(axis=2) < 255) & (aF[:, :, 0] > 140) & (aF[:, :, 1] < 90)
    ys_r, xs_r = np.nonzero(red)
    if len(ys_r) == 0:
        chk("errorbar_segments", False, "没量到误差棒的红像素")
    else:
        # 误差棒应跨越 y=5±1 的范围：在数据坐标里占 1/5 的纵向跨度
        span = (ys_r.max() - ys_r.min()) / float(aF.shape[0])
        # 5 个点 -> 5 根竖线各自独立；按列聚成 5 组
        cols = np.unique(xs_r)
        groups = 1 + int((np.diff(cols) > 3).sum())
        chk("errorbar_segments",
            span > 0.15 and groups >= 5,
            "纵向占比 %.2f（应 >0.15），竖线组数 %d（应 ≥5）" % (span, groups))

    # --- G：柱状（阶梯填充法）——宽度必须精确等于 width_frac
    gpG = op.new_graph("ST_G")
    E.set_page(op, gpG, PW, PH)
    gpG.activate()
    op.lt_exec("layer.left=12;layer.top=14;layer.width=78;layer.height=76;"
               "layer.x.type=0;layer.x.from=0;layer.x.to=6;"
               "layer.y.type=0;layer.y.from=0;layer.y.to=10;")
    P.delete_auto_titles(op, gpG[0])
    P.add_bar_series(op, gpG[0], [1, 2, 3, 4, 5], [4, 7, 5, 8, 6],
                     width_frac=0.6, color=(0, 0, 0),
                     fill_color=(120, 160, 200), lw=1.0)
    P.set_axis(op, gpG[0], xlim=(0, 6), ylim=(0, 10))
    aG = E.shot(gpG, os.path.join(HERE, "_stG.png"), int(PW * 600))
    mG = K.color_mask(aG, (120, 160, 200), tol=20)
    if mG.sum() < 1000:
        chk("bar_width", False, "没量到填充色（%d px）" % mG.sum())
    else:
        rowG = mG[int(mG.shape[0] * 0.75)]
        runsG, curG = [], 0
        for v in rowG:
            if v:
                curG += 1
            elif curG:
                runsG.append(curG)
                curG = 0
        if curG:
            runsG.append(curG)
        runsG = [r for r in runsG if r > 20]
        # 图层宽 78% * 3600px = 2808px，x 跨度 6 -> 每个数据单位 468px
        want_px = 468.0 * 0.6
        got_px = float(np.median(runsG)) if runsG else 0.0
        chk("bar_width", runsG and abs(got_px - want_px) <= 30,
            "柱宽 %.0f px，期望 %.0f px（width_frac 0.6）" % (got_px, want_px))

    # ==================================================================
    for fn in ("_stA.png", "_stB0.png", "_stB1.png", "_stB2.png",
               "_stC.png", "_stD0.png", "_stD1.png", "_st_img.png",
               "_stF.png", "_stG.png"):
        p = os.path.join(HERE, fn)
        if os.path.isfile(p):
            os.remove(p)
    print("\n验收：%d 项失败" % len(fails))
    if fails:
        print("  失败项：" + ", ".join(fails))
        return 1
    return 0


if __name__ == "__main__":
    # `--help` 要能在**没有 env.json / 没有 Origin** 的机器上正常返回，
    # 否则一个只想看看这是什么的人会先吃到一堆报错。
    if any(x in sys.argv for x in ("-h", "--help")):
        print(__doc__)
        raise SystemExit(0)
    sys.exit(main())
