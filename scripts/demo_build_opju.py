# -*- coding: utf-8 -*-
"""demo_build_opju —— 生成一个"可动画化"的示例工程，供 `okit.py demo` 用。

为什么需要它
------------
技能包不能带真实论文素材（版权 + 体积），但**必须有一条能在别人机器上跑通的路**。
所以这里用合成数据现场造一个结构完整的工程：

  Data    : t / L1 / L2 / L3（列名不是保留名，都有 long name）
  Markers : 3 组 x/y，用来演示"标点沿曲线移动"
  Guides  : 3 组 3 列（x / y / 空列），用来演示"峰值引线延时出现"
  Graph   : 三条曲线 + 三组标记 + 三组引线
  Texts   : 两个独立 Text 对象（固定位置，按时刻显隐）

造出来的工程满足 `check_animatable.py` 的 5 条契约，所以
demo 跑通 = 链路（建 → 探 → 渲 → 合 → 评）全通。

**加曲线只能用 `origin_prims.add_plot`**：LabTalk 的
`plotxy iy:=[Data]1!(1,2)` 在本机返回 True 但 plot 数为 0（又一处静默失败），
而 `add_plot` 有返回值可校验。

用法
----
    python demo_build_opju.py --out demo/demo.opju
"""
from __future__ import annotations

import argparse
import math
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import session as S                                            # noqa: E402
import origin_prims as P                                       # noqa: E402


def hump(n, peak, amp, rise, fall):
    """先升后降的曲线：第 peak 行到顶。这样"峰值引线"才有意义。"""
    out = []
    for i in range(n):
        if i <= peak:
            out.append(round(amp * (1 - math.exp(-i / rise)), 4))
        else:
            out.append(round(amp * (1 - math.exp(-peak / rise))
                             * (1 - (i - peak) / fall), 4))
    return [max(0.0, v) for v in out]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成可动画化的示例 opju（需要 Origin）")
    ap.add_argument("--out", default=os.path.join("demo", "demo.opju"))
    ap.add_argument("--rows", type=int, default=40)
    a = ap.parse_args(argv)

    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    n = a.rows

    op = S.boot()
    try:
        # ---- 数据表 ------------------------------------------------------
        ws = op.new_sheet("w", lname="Data")
        bdata = ws.get_book()
        bdata.activate()
        t = [float(i) for i in range(n)]
        curves = [hump(n, 26, 0.70, 10.0, 26.0),
                  hump(n, 20, 0.45, 9.0, 30.0),
                  hump(n, 33, 0.22, 12.0, 30.0)]
        for j, (nm, vals) in enumerate(zip(("t", "L1", "L2", "L3"), [t] + curves)):
            ws.from_list(j, vals)
            ws.set_label(j, nm, "L")
        op.lt_exec('win -a %s; wks.col1.type = 4;' % bdata.name)   # t 设为 X
        print("  Data    : %s shape=%s" % (bdata.name, ws.shape))

        # ---- 标记点表（3 组 × 2 列）--------------------------------------
        mk = op.new_sheet("w", lname="Markers")
        bmk = mk.get_book()
        bmk.activate()
        step = max(1, n // 8)
        op.lt_exec("wks.nrows = %d;" % len(range(0, n, step)))
        for gi, vals in enumerate(curves):
            idx = list(range(0, n, step))
            mk.from_list(gi * 2, [float(i) for i in idx])
            mk.from_list(gi * 2 + 1, [vals[i] for i in idx])
            mk.set_label(gi * 2, "x%d" % (gi + 1), "L")
            mk.set_label(gi * 2 + 1, "y%d" % (gi + 1), "L")
        print("  Markers : %s shape=%s" % (bmk.name, mk.shape))

        # ---- 引线表（3 组 × 3 列）----------------------------------------
        pk = [max(range(n), key=lambda i, v=v: v[i]) for v in curves]
        gd = op.new_sheet("w", lname="Guides")
        bgd = gd.get_book()
        bgd.activate()
        op.lt_exec("wks.nrows = 3;")
        for gi, (ci, vals) in enumerate(zip(pk, curves)):
            gd.from_list(gi * 3 + 0, [float(ci), float(ci), float(ci)])
            gd.from_list(gi * 3 + 1, [0.0, vals[ci], vals[ci]])
            gd.from_list(gi * 3 + 2, [0.0, 0.0, 0.0])
            for k in range(3):
                gd.set_label(gi * 3 + k, "g%d_%d" % (gi + 1, k + 1), "L")
        print("  Guides  : %s shape=%s 峰值行=%s" % (bgd.name, gd.shape, pk))

        # ---- 图 ----------------------------------------------------------
        gp = op.new_graph("Demo")
        gp.activate()
        gl = gp[0]
        for ci in range(3):
            P.add_plot(gl, ws, "t", "L%d" % (ci + 1), kind="y")
        for gi in range(3):
            P.add_plot(gl, mk, "x%d" % (gi + 1), "y%d" % (gi + 1), kind="s")
        for gi in range(3):
            P.add_plot(gl, gd, "g%d_1" % (gi + 1), "g%d_2" % (gi + 1), kind="l")
        P.set_axis(op, gl, xlim=(0, n - 1), ylim=(0, 0.8))
        op.lt_exec('xb.text$="Time [min]"; yl.text$="Response [-]";')
        print("  Graph   : %s plots=%d" % (gp.name, len(gl.plot_list())))

        # ---- 文本对象 ----------------------------------------------------
        gp.activate()
        gl.add_label("(a) demo", 0.06, 0.92)
        gl.add_label("peak = %.3f" % curves[0][pk[0]], 0.62, 0.14)

        op.save(out)
        print("已保存", out)
    finally:
        S.exit(op)
    return 0


if __name__ == "__main__":
    sys.exit(main())
