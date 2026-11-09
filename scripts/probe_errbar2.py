# -*- coding: utf-8 -*-
"""probe_errbar2.py —— 误差棒第二轮探针：从"列类型"切入。

第一轮（probe_extra.py）试了 9 个直接命令，全部无效：
    set -eb / plot.errorbar.show / plot.eb=1 / layer -eb / plotxy -eb
其中 5 个 exec=False（语法不认），4 个 exec=True 但像素零变化。

Origin 里误差棒通常是**列的 plot designation** 决定的：列被标成 yEr 后，
建图时 Origin 自己就把误差棒画上。所以这一轮改成：
    先 `wks.col3.type = N`（N=0..7），**再** add_plot，然后量像素。
同时试 `axis` 取值——本项目一直用 `wks.colN.axis=4` 标 X、`=1` 标 Y，
说明 `.axis` 和 `.type` 是两套不同的枚举，都要试。

判据：误差棒是曲线**上下方**的竖线。在曲线不经过的上下两条窄带里
数暗像素，与"纯线图基线"相比明显增加才算有效。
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
import origin_prims as P                                      # noqa: E402

PAGE_W, PAGE_H, OUTW = 4.0, 2.0, 2400
TMP = os.path.join(HERE, "_probe_errbar2")
os.makedirs(TMP, exist_ok=True)
SEQ = [0]


def fresh(op, tag):
    SEQ[0] += 1
    gp, gl, _ = E.new_page(op, "%s%d" % (tag, SEQ[0]), PAGE_W, PAGE_H)
    gp.activate()
    op.lt_exec("win -a %s;" % gp.name)
    return gp, gl


def bands(gp, tag):
    p = os.path.join(TMP, tag + ".png")
    E.shot(gp, p, OUTW)
    im = np.asarray(Image.open(p).convert("RGB")).astype(int)
    d = im.max(axis=2) < 170
    H, W = d.shape
    x0, x1 = int(W * 0.13), int(W * 0.90)
    up = int(d[int(H * 0.20):int(H * 0.30), x0:x1].sum())
    dn = int(d[int(H * 0.66):int(H * 0.76), x0:x1].sum())
    return up, dn


def build(op, tag, col_axis=None, col_type=None, kind="y"):
    """建图。col_axis/col_type 在**建图之前**写到第 3 列。"""
    gp, gl = fresh(op, tag)
    P.set_axis(op, gl, left=12, top=14, width=80, height=72,
               xlim=(0, 6), ylim=(0, 9))
    wb = op.new_book()
    ws = wb[0]
    ws.from_list(0, [1, 2, 3, 4, 5], lname="t")
    ws.from_list(1, [4.5, 4.6, 4.4, 4.5, 4.6], lname="sig")
    ws.from_list(2, [1.4, 1.4, 1.4, 1.4, 1.4], lname="sigerr")
    op.lt_exec("win -a %s; wks.col1.axis=4;wks.col2.axis=1;" % wb.name)
    if col_axis is not None:
        op.lt_exec("win -a %s; wks.col3.axis=%d;"
                   "wks.col3.type=%d;" % (wb.name, col_axis, col_axis))
    if col_type is not None:
        op.lt_exec("win -a %s; wks.col3.axis=%d;"
                   "wks.col3.type=%d;" % (wb.name, col_type, col_type))
    op.lt_exec("win -a %s; layer -s 1;" % gp.name)
    p = P.add_plot(gl, ws, "t", "sig", kind=kind)
    P.set_style(op, p, color=(0, 0, 0), lw=1.4, layer=gl, symbol=0)
    P.set_axis(op, gl, xlim=(0, 6), ylim=(0, 9))
    return gp, gl, wb, ws


def main():
    ap = argparse.ArgumentParser(
        description="误差棒 第二轮探针（会在**你自己的 Origin 里真的跑一遍**，"
                    "并把逐候选截图写到 scripts/_probe_*/）")
    ap.add_argument("--out", default=None, help="结果 JSON 路径（可选）")
    a = ap.parse_args()
    globals()["_OUT_OVERRIDE"] = a.out

    E.kill_origin()
    op = E.start(show=False)
    res = {}

    gp, gl, _, _ = build(op, "base")
    b_up, b_dn = bands(gp, "base")
    print("基线（无第3列指定） 上=%d 下=%d" % (b_up, b_dn))
    res["baseline"] = dict(up=b_up, dn=b_dn)

    for kind in ("y", "s"):
        for N in range(0, 8):
            tag = "c%d%s" % (N, kind)
            try:
                gp, gl, _, _ = build(op, tag, col_type=N, kind=kind)
                up, dn = bands(gp, tag)
                du, dd = up - b_up, dn - b_dn
                hit = (du > 400 and dd > 400)
                print("  type=%d kind=%s  上%+7d 下%+7d  %s"
                      % (N, kind, du, dd, "<<< 有效" if hit else ""))
                res[tag] = dict(d_up=du, d_dn=dd, hit=hit)
            except Exception as e:
                print("  type=%d kind=%s  异常 %s" % (N, kind, str(e)[:60]))
                res[tag] = {"error": str(e)[:120]}

    json.dump(res, open(os.path.join(HERE, "_probe_errbar2.json"), "w",
                        encoding="utf-8"), indent=1, ensure_ascii=False)
    E.kill_origin()
    print("\n-> _probe_errbar2.json")

if __name__ == "__main__":
    main()
