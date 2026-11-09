# -*- coding: utf-8 -*-
"""selftest_origin.py —— 用活的 Origin 验收 `env.json` 的文字模型。

`calibrate.py` 只是**量**出常数，量得对不对必须回代验证：
    给定目标墨迹框（页面像素）→ 算锚点 → 写进 Origin → 导出 → 量真实墨迹
    → 残差必须 < 2 px，否则模型不可用。

这是 P2 的核心验收点。模型错了，后面每个文字都会偏，而"看图"发现不了
（模型看不见图，只能靠数字）。

用法：
    python selftest_origin.py              # 默认 12 个用例
    python selftest_origin.py --page 12.3417x10.1883
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import envlib as E                                            # noqa: E402
import figkit as K                                            # noqa: E402


def place_text(gl, page_w_px, page_h_px, text, fs, target_ink_xy, env,
               bold=False, margin=3.0):
    """用 figkit 的唯一入口反算锚点，把**墨迹左上角**放到目标页面像素处。"""
    ov = K.overlay_axes(margin)
    lx, ly = K.anchor_for_ink(text, fs, env, target_ink_xy, bold=bold,
                              layer=ov, page_px=(page_w_px, page_h_px))
    body = K.rich_text(text, [bold] * len(text.split("\n"))) if bold else text
    lab = gl.add_label(body, lx, ly)
    lab.set_int("font", env.font_id)
    lab.set_int("fsize", int(round(fs)))
    return lab


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", default="12.3417x10.1883")
    ap.add_argument("--env", default=os.path.join(HERE, "env.json"))
    ap.add_argument("--keep-origin", action="store_true")
    a = ap.parse_args()

    env = K.Env(a.env)
    pw, ph = [float(v) for v in a.page.lower().split("x")]
    w_px, h_px = env.page_from_size(pw, ph)
    print("页面 %.4f x %.4f in -> %d x %d px @ %.1f dpi"
          % (pw, ph, w_px, h_px, env.dpi))

    if not a.keep_origin:
        E.kill_origin()
    op = E.start(show=False)

    # 覆盖 R3/Q3 实际用到的字号与字串类型：
    #   纯数字（最窄、墨迹/advance 比最差）、大小写混排、全大写、带降部、
    #   带上标、粗体、多行、大字号标题
    cases = [
        ("0", 12, False), ("100", 12, False), ("1.5", 11, False),
        ("Time (min)", 13, False), ("TEMPERATURE", 13, False),
        ("jog peak", 10, False), ("x²+y²", 10, False),
        ("(a)", 15, True), ("Fig. 3", 16, True),
        ("Near-field", 10, False), ("Far-field", 9, False),
        ("Line one\nLine two", 11, False),
    ]

    results = []
    for text, fs, bold in cases:
        gp, gl, info = E.new_page(op, "st_%d" % len(results), pw, ph)
        gp.activate()
        op.lt_exec("win -a %s;" % gp.name)
        # 目标墨迹左上角：放在页面中偏上，避开布局边界
        tx, ty = w_px * 0.30, h_px * 0.35
        base = E.shot(gp, os.path.join(HERE, "_st0.png"), w_px)
        lab = place_text(gl, w_px, h_px, text, fs, (tx, ty), env, bold=bold)
        cur = E.shot(gp, os.path.join(HERE, "_st1.png"), w_px)
        bb = E.ink_bbox(E.diff_mask(base, cur, 30))
        lab.remove()
        if bb is None:
            results.append(dict(text=text, fs=fs, bold=bold, err="no ink"))
            print("  %-18r fs=%2d bold=%d -> 无墨迹" % (text, fs, bold))
            continue
        x0, y0, x1, y1, n = bb
        dx, dy = x0 - tx, y0 - ty
        dw = (x1 - x0 + 1) - K.ink(text, fs, env, bold=bold).lines[0]["w"]
        results.append(dict(text=text, fs=fs, bold=bold,
                            dx=float(dx), dy=float(dy), dW=float(dw), px=n))
        print("  %-18r fs=%2d bold=%d -> dx=%+5.1f dy=%+5.1f dW=%+5.1f px  (n=%d)"
              % (text, fs, bold, dx, dy, dw, n))

    good = [r for r in results if "dx" in r]
    if not good:
        print("!! 没有任何用例产出墨迹")
        return 2
    dxs = np.array([r["dx"] for r in good])
    dys = np.array([r["dy"] for r in good])
    print("\n残差统计（页面像素 @ %.0f dpi）：" % env.dpi)
    print("  dx  中位 %+.2f  |最大| %.2f" % (np.median(dxs), np.abs(dxs).max()))
    print("  dy  中位 %+.2f  |最大| %.2f" % (np.median(dys), np.abs(dys).max()))
    print("  dW  中位 %+.2f  |最大| %.2f"
          % (np.median([r["dW"] for r in good]),
             np.abs([r["dW"] for r in good]).max()))

    # 验收线：R3/Q3 的 D0 要求是"元素 bbox ≤3px"，文字模型留 2px 余量
    bad = [r for r in good if abs(r["dx"]) > 2.0 or abs(r["dy"]) > 2.0]
    for fn in ("_st0.png", "_st1.png"):
        p = os.path.join(HERE, fn)
        if os.path.isfile(p):
            os.remove(p)
    print("\n验收：%d/%d 用例 |dx|,|dy| ≤ 2 px" % (len(good) - len(bad), len(good)))
    if bad:
        print("未通过：")
        for r in bad:
            print("   %-18r dx=%+.1f dy=%+.1f" % (r["text"], r["dx"], r["dy"]))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
