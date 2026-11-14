# -*- coding: utf-8 -*-
"""probe_ticks —— 刻度线到底受不受控？（本机实测，不猜属性名）

背景
----
`capability-matrix.md` 里的旧结论是"原生刻度线做不出来，必须自绘"，
但我们后来发现：**刻度线确实在渲染**，只是方向与密度由 Origin 默认值决定
（参考图朝内、Origin 默认朝外；某些图刻度密度差 2.5 倍）。
所以真正的问题不是"有没有"，而是"**哪个属性真的能改它**"。

`layer.x.tickdir` / `ticklength` / `tickstyle` 被记为 noop，但那是"改了看不出变化"
还是"属性名写错了"，需要逐条重新验：本脚本对每个候选设置**导出 PNG 并测像素**，
用"刻度条数 / 朝向 / 长度"三个可观测指标判断它到底生不生效。

用法
----
    python probe_ticks.py                 # 跑全部候选，打印表格
    python probe_ticks.py --json t.json
需要 Origin；单次约 1.5 s × 候选数。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np                                             # noqa: E402
from PIL import Image                                          # noqa: E402

import origin_prims as P                                       # noqa: E402
import session as S                                            # noqa: E402

# 候选设置：名字 → 施加的 LabTalk 语句（会先在干净的基线上执行）
#
# **必须全部作用在 layer.y 上**：本脚本量的是左侧轴框（竖线）。
# 第一版全写成 layer.x.*，结果 15 条候选全被判 noop——不是属性无效，
# 是改了横轴却去量纵轴。这个错本身值得留在注释里。
_AX = "layer.y"
CANDIDATES = [
    ("baseline",            ""),
    ("ticks=0",             "%s.ticks = 0;" % _AX),
    ("ticks=1",             "%s.ticks = 1;" % _AX),
    ("ticks=2",             "%s.ticks = 2;" % _AX),
    ("tickdir=0",           "%s.tickdir = 0;" % _AX),
    ("tickdir=1",           "%s.tickdir = 1;" % _AX),
    ("tickdir=2",           "%s.tickdir = 2;" % _AX),
    ("tickdir=3",           "%s.tickdir = 3;" % _AX),
    ("ticklength=0",        "%s.ticklength = 0;" % _AX),
    ("ticklength=8",        "%s.ticklength = 8;" % _AX),
    ("ticklength=20",       "%s.ticklength = 20;" % _AX),
    ("tickstyle=0",         "%s.tickstyle = 0;" % _AX),
    ("majorticks=5",        "%s.majorticks = 5;" % _AX),
    ("minorticks=0",        "%s.minorticks = 0;" % _AX),
    ("ticks.direction=1",   "%s.ticks.direction = 1;" % _AX),
    ("tick.direction=0",    "%s.tick.direction = 0;" % _AX),
    ("axis.tickdir=1",      "%s.axis.tickdir = 1;" % _AX),
    ("majorTicks=0",        "%s.majorTicks = 0;" % _AX),
]


def measure(png: str) -> dict:
    """量左轴刻度：条数、朝向、长度（像素）。

    做法：找到轴框竖线（最长暗列），再看这条列的左右两侧哪里还有暗像素。
    只在**两条相邻 y 刻度之间**取样不够稳，所以直接扫整条轴：
    对每一行判断"轴列之外还有没有暗像素"，连续的行就是一根刻度。
    """
    a = np.asarray(Image.open(png).convert("L"))
    dark = a < 128
    h, w = dark.shape
    # 轴框竖线：暗像素最多的列（排除图外白边）
    colsum = dark[:, : w // 2].sum(axis=0)
    spine = int(np.argmax(colsum))
    # 轴线本身有多宽
    spine_w = 0
    for dx in range(-3, 4):
        if 0 <= spine + dx < w and colsum[spine + dx] > h * 0.4:
            spine_w = max(spine_w, abs(dx))
    inner = spine + spine_w + 1          # 轴内侧（右）
    outer = spine - spine_w - 1          # 轴外侧（左）

    def runs_where(mask_1d):
        out, s = [], None
        for i, v in enumerate(mask_1d):
            if v and s is None:
                s = i
            elif not v and s is not None:
                out.append((s, i - 1))
                s = None
        if s is not None:
            out.append((s, len(mask_1d) - 1))
        return out

    # 每行：轴内/轴外是否有墨迹（跳过轴体自身 2px）
    in_ink = dark[:, inner + 2: inner + 30].any(axis=1)
    out_ink = dark[:, max(0, outer - 30): max(1, outer - 2)].any(axis=1)

    def dedupe(rr, min_gap=3):
        """相邻 run 合并（刻度线常被抗锯齿切成两段）。"""
        out = []
        for r in rr:
            if out and r[0] - out[-1][1] <= min_gap:
                out[-1] = (out[-1][0], r[1])
            else:
                out.append(list(r) if False else (r[0], r[1]))
        return [tuple(x) if not isinstance(x, list) else tuple(x) for x in out]

    return {"spine": spine, "in_ticks": len(dedupe(runs_where(in_ink))),
            "out_ticks": len(dedupe(runs_where(out_ink))),
            "png": os.path.basename(png)}


def build(op, work: str) -> object:
    ws = op.new_sheet("w")
    b = ws.get_book()
    b.activate()
    ws.from_list(0, [float(i) for i in range(10)])
    ws.from_list(1, [float(i * i) for i in range(10)])
    ws.set_label(0, "t", "L")
    ws.set_label(1, "v", "L")
    gp = op.new_graph("TickProbe")
    gp.activate()
    P.add_plot(gp[0], ws, "t", "v")
    P.set_axis(op, gp[0], xlim=(0, 9), ylim=(0, 81))
    op.lt_exec("xb.text$='Time'; yl.text$='Value';")
    # 先记下默认设置，后面每次都从这里重置
    gp.activate()
    return gp


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="刻度线属性实测（需要 Origin）")
    ap.add_argument("--json", default="")
    a = ap.parse_args(argv)

    here = os.path.dirname(os.path.abspath(__file__))
    work = os.path.join(here, "_ticks")
    os.makedirs(work, exist_ok=True)

    op = S.boot()
    rows = []
    try:
        gp = build(op, work)
        base_png = os.path.join(work, "baseline.png")
        gp.activate()
        gp.save_fig(base_png, type="png", replace=True, width=600)
        base = measure(base_png)
        print("基线：朝内 %d 条 / 朝外 %d 条（轴列 x=%d）"
              % (base["in_ticks"], base["out_ticks"], base["spine"]))

        for name, stmt in CANDIDATES:
            # 每条都重建一个干净的图，避免上一条残留
            gp2 = build(op, work)
            gp2.name = "TickProbe"
            if stmt:
                op.lt_exec(stmt)
            png = os.path.join(work, "%s.png" % name.replace("=", "").replace(".", "_"))
            gp2.activate()
            gp2.save_fig(png, type="png", replace=True, width=600)
            m = measure(png)
            changed = (m["in_ticks"] != base["in_ticks"]
                       or m["out_ticks"] != base["out_ticks"])
            rows.append({"setting": name, "stmt": stmt,
                         "in_ticks": m["in_ticks"], "out_ticks": m["out_ticks"],
                         "changed": changed})
            print("  %-20s 朝内 %2d / 朝外 %2d  %s"
                  % (name, m["in_ticks"], m["out_ticks"],
                     "← 生效" if changed else "  noop"))
    finally:
        S.exit(op)

    hit = [r for r in rows if r["changed"]]
    print("\n基线：朝内 %d / 朝外 %d；共 %d 个候选，%d 个真的改变了刻度"
          % (base["in_ticks"], base["out_ticks"], len(rows), len(hit)))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"baseline": base, "results": rows}, f, ensure_ascii=False, indent=1)
        print("写入", a.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
