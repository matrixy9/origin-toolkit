# -*- coding: utf-8 -*-
"""probe_extra.py —— 误差棒 / 柱状 的原语探针（P10）。

## 为什么单独一个文件

`probe_capability.py` 里的 15 项是"已进案例"的原语。这两项还没进案例，
所以先在这里把**候选写法**摸清，确认后写进 `origin_prims.py`，
再补对照图。探针结论（哪个写法有效/无效）会并入 `caps.json`。

## 判据

一律用**像素差**，不看 `lt_exec` 的返回值——本代码库已经证明
`exec=True` 完全可能什么都没做（见 known-limits 附录 B2、D1、E2）。

误差棒：曲线本身是纯实线，误差棒是"竖线 + 横帽"。
        在**曲线上下方**各取一条窄带量非背景像素（曲线不经过那里）。
柱状：  量柱子的像素宽度与颜色。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import envlib as E                                            # noqa: E402

PAGE_W, PAGE_H, OUTW = 4.0, 2.0, 2400
TMP = os.path.join(HERE, "_probe_extra")
os.makedirs(TMP, exist_ok=True)
SEQ = [0]


def fresh(op, tag="px"):
    SEQ[0] += 1
    gp, gl, info = E.new_page(op, "%s%d" % (tag, SEQ[0]), PAGE_W, PAGE_H)
    gp.activate()
    op.lt_exec("win -a %s;" % gp.name)
    return gp, gl, info


def shot(gp, name):
    p = os.path.join(TMP, name)
    E.shot(gp, p, OUTW)
    return np.asarray(Image.open(p).convert("RGB")).astype(int)


def dark(im, thr=170):
    return im.max(axis=2) < thr


# ==========================================================================
# 误差棒
# ==========================================================================

def make_ey_sheet(op, tag):
    """x / y / ey 三列。y 值在页面中部，ey 足够大以便与曲线分离。"""
    wb = op.new_book()
    ws = wb[0]
    xs = [1, 2, 3, 4, 5]
    ys = [3.0, 5.0, 4.0, 6.0, 3.5]
    es = [1.5, 1.5, 1.5, 1.5, 1.5]
    ws.from_list(0, xs, lname="t")
    ws.from_list(1, ys, lname="sig")
    ws.from_list(2, es, lname="sigerr")
    op.lt_exec("win -a %s; wks.col1.axis=4;wks.col2.axis=1;" % wb.name)
    return wb, ws


def band_pixels(im, gl, y_from_frac, y_to_frac):
    """在图层内某个纵向带里数暗像素（用来抓误差棒的竖线）。"""
    H, W = im.shape[:2]
    d = dark(im)
    y0 = int(H * y_from_frac)
    y1 = int(H * y_to_frac)
    x0 = int(W * 0.10)
    x1 = int(W * 0.92)
    return int(d[y0:y1, x0:x1].sum())


def probe_errorbar(op):
    print("\n[errorbar]")
    res = {}

    # 基线：纯线图，无符号
    gp, gl, _ = fresh(op, "eb")
    P.set_axis(op, gl, left=12, top=14, width=80, height=72,
               xlim=(0, 6), ylim=(0, 9))
    wb, ws = make_ey_sheet(op, "eb")
    op.lt_exec("win -a %s; layer -s 1;" % gp.name)
    p = P.add_plot(gl, ws, "t", "sig", kind="y")
    P.set_style(op, p, color=(0, 0, 0), lw=1.4, layer=gl, symbol=0)
    P.set_axis(op, gl, xlim=(0, 6), ylim=(0, 9))
    names = [gp[k].name for k in range(int(op.lt_float("page.nlayers")))]
    im0 = shot(gp, "eb_base.png")
    # 曲线 y=3..6 在 0..9 里的位置：上面留 1/3，下面留 1/3
    base_up = band_pixels(im0, gl, 0.06, 0.28)
    base_dn = band_pixels(im0, gl, 0.72, 0.94)
    print("  基线 上带=%d 下带=%d" % (base_up, base_dn))
    res["baseline"] = dict(up=base_up, dn=base_dn)

    CANDS = [
        ("set -eb",            "set %%C -eb 1;"),
        ("set -eb (第3列)",     "set %%C -eb 3;"),
        ("plot.errorbar.show", "layer.plot1.errorbar.show=1;"),
        ("plot.eb=1",          "layer.plot1.eb=1;"),
        ("col.type=6",         "wks.col3.type=6;"),
        ("col.axis=5",         "wks.col3.axis=5;"),
        ("col.axis=6",         "wks.col3.axis=6;"),
        ("plotxy -eb",         "plotxy iy:=(1,2) plot:=201;"),
        ("layer -eb",          "layer -eb 1;"),
    ]
    # 每试一个候选都**新建一张页面**（而不是重启 Origin）。
    # 重启会让 originpro 的 COM 引用失效：`E.kill_origin(); E.start()` 在
    # 同一进程里第二次调用会抛 "RPC 服务器不可用"（实测）。
    def new_eb_graph(tag):
        gp2, gl2, _ = fresh(op, tag)
        P.set_axis(op, gl2, left=12, top=14, width=80, height=72,
                   xlim=(0, 6), ylim=(0, 9))
        wb2, ws2 = make_ey_sheet(op, tag)
        op.lt_exec("win -a %s; layer -s 1;" % gp2.name)
        p2 = P.add_plot(gl2, ws2, "t", "sig", kind="y")
        P.set_style(op, p2, color=(0, 0, 0), lw=1.4, layer=gl2, symbol=0)
        P.set_axis(op, gl2, xlim=(0, 6), ylim=(0, 9))
        return gp2, gl2

    for nm, cmd in CANDS:
        gp, gl = new_eb_graph("ebx")
        ok = op.lt_exec("win -a %s; layer -s 1; %s" % (gp.name, cmd))
        im = shot(gp, "eb_%s.png" % nm.replace(" ", "_").replace("/", ""))
        up = band_pixels(im, gl, 0.06, 0.28)
        dn = band_pixels(im, gl, 0.72, 0.94)
        du, dd = up - base_up, dn - base_dn
        changed = (abs(du) > 200 or abs(dd) > 200)
        print("  %-20s exec=%-5s 上%+7d 下%+7d  %s"
              % (nm, ok, du, dd, "<<< 有效" if changed else "无效"))
        res[nm] = dict(exec=bool(ok), d_up=du, d_dn=dd, changed=changed)
    return res


# ==========================================================================
# 柱状
# ==========================================================================

def probe_bar(op):
    print("\n[bar]")
    res = {}
    E.kill_origin()
    op = E.start(show=False)
    gp, gl, _ = fresh(op, "bar")
    P.set_axis(op, gl, left=12, top=14, width=80, height=72,
               xlim=(0, 6), ylim=(0, 10))
    wb = op.new_book()
    ws = wb[0]
    ws.from_list(0, [1, 2, 3, 4, 5], lname="grp")
    ws.from_list(1, [4, 7, 5, 8, 6], lname="val")
    op.lt_exec("win -a %s; wks.col1.axis=4;wks.col2.axis=1;" % wb.name)
    gp.activate()
    op.lt_exec("win -a %s; layer -s 1;" % gp.name)
    p = P.add_plot(gl, ws, "grp", "val", kind="b")
    P.set_axis(op, gl, xlim=(0, 6), ylim=(0, 10))
    im = shot(gp, "bar_base.png")
    d = dark(im)
    # 找最左一根柱子的像素宽度（在下半部分扫一行）
    H, W = d.shape
    row = d[int(H * 0.80)]
    runs, cur = [], 0
    for v in row:
        if v:
            cur += 1
        elif cur:
            runs.append(cur)
            cur = 0
    if cur:
        runs.append(cur)
    print("  默认柱宽像素段:", runs[:8])
    res["default_widths"] = runs[:8]

    # 柱宽 / 间隔
    for nm, cmd in [
        ("plot.gap=20",      "layer.plot1.gap=20;"),
        ("plot.width=50",    "layer.plot1.width=50;"),
        ("set -w 50",        "set %C -w 50;"),
        ("set -wp 50",       "set %C -wp 50;"),
    ]:
        ok = op.lt_exec("win -a %s; layer -s 1; %s" % (gp.name, cmd))
        im2 = shot(gp, "bar_%s.png" % nm.replace(" ", "_").replace("=", ""))
        d2 = dark(im2)
        row2 = d2[int(H * 0.80)]
        runs2, cur = [], 0
        for v in row2:
            if v:
                cur += 1
            elif cur:
                runs2.append(cur)
                cur = 0
        if cur:
            runs2.append(cur)
        print("  %-16s exec=%-5s 柱宽段=%s %s"
              % (nm, ok, runs2[:6],
                 "<<< 有效" if runs2[:6] != runs[:6] else "无效"))
        res[nm] = dict(exec=bool(ok), widths=runs2[:6],
                       changed=runs2[:6] != runs[:6])

    # 填充色
    for nm, cmd in [
        ("set -cse red",   "set %C -cse color(255,0,0);"),
        ("set -fcolor",    "set %C -fcolor 1 color(255,0,0);"),
        ("plot.color",     "layer.plot1.color=color(255,0,0);"),
    ]:
        ok = op.lt_exec("win -a %s; layer -s 1; %s" % (gp.name, cmd))
        im3 = shot(gp, "bar_%s.png" % nm.replace(" ", "_"))
        a = im3.reshape(-1, 3)
        red = int(((a[:, 0] > 180) & (a[:, 1] < 90) & (a[:, 2] < 90)).sum())
        print("  %-16s exec=%-5s 红色像素=%6d %s"
              % (nm, ok, red, "<<< 有效" if red > 5000 else "无效"))
        res[nm] = dict(exec=bool(ok), red=red, changed=red > 5000)

    # 边框
    for nm, cmd in [
        ("plot.linewidth", "layer.plot1.linewidth=0;"),
        ("set -el 0",      "set %C -el 0;"),
    ]:
        ok = op.lt_exec("win -a %s; layer -s 1; %s" % (gp.name, cmd))
        im4 = shot(gp, "bar_%s.png" % nm.replace(" ", "_"))
        black = int((im4.reshape(-1, 3).max(axis=1) < 60).sum())
        print("  %-16s exec=%-5s 黑像素=%6d" % (nm, ok, black))
        res[nm] = dict(exec=bool(ok), black=black)
    return res


# ==========================================================================
import origin_prims as P                                      # noqa: E402


def main():
    ap = argparse.ArgumentParser(
        description="误差棒/柱状 第一轮探针（会在**你自己的 Origin 里真的跑一遍**，"
                    "并把逐候选截图写到 scripts/_probe_*/）")
    ap.add_argument("--out", default=None, help="结果 JSON 路径（可选）")
    a = ap.parse_args()
    globals()["_OUT_OVERRIDE"] = a.out

    E.kill_origin()
    op = E.start(show=False)
    out = {}
    try:
        out["errorbar"] = probe_errorbar(op)
    except Exception as e:
        import traceback
        traceback.print_exc(limit=4)
        out["errorbar"] = {"error": str(e)}
    try:
        out["bar"] = probe_bar(op)
    except Exception as e:
        import traceback
        traceback.print_exc(limit=4)
        out["bar"] = {"error": str(e)}
    E.kill_origin()
    p = os.path.join(HERE, "_probe_extra.json")
    json.dump(out, open(p, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("\n-> %s" % p)

if __name__ == "__main__":
    main()
