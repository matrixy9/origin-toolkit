# -*- coding: utf-8 -*-
"""solve_ticks —— 从参考图量刻度线：方向、长度、条数、位置。

为什么需要它
------------
刻度线一直是这个项目里**最脏的一块**：Origin 的 `tickdir` / `ticklength` /
`tickstyle` 都改不动（实测 noop），`layer.<axis>.ticks` 的语义又和名字不符；
结果是刻度完全由 Origin 默认决定——朝外、密度跟参考图不一样，
而 `qa_compare` 里没有"刻度"这一项，所以案例一直判 D1（假绿）。

本脚本只做量测（不改图），产出的 `ticks.json` 交给：
  * `origin_prims.suppress_axis_ticks()` —— 关掉原生刻度
  * `origin_prims.draw_ticks()` —— 按量到的位置/长度/方向自绘
  * `qa_compare.py` —— 验收时对比刻度几何（同一套检测器，口径一致）

用法
----
    python solve_ticks.py <图.png> [--profile profile.json] [--out ticks.json]
    python solve_ticks.py --selftest        # 合成图自检，不读外部文件
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import numpy as np                                             # noqa: E402
from PIL import Image, ImageDraw                               # noqa: E402

MAX_TICK = 60          # 单根刻度的最大像素长度（超过就是数据线，不是刻度）


def _dark(path_or_arr) -> np.ndarray:
    if isinstance(path_or_arr, np.ndarray):
        return path_or_arr
    a = np.asarray(Image.open(path_or_arr).convert("L"))
    return a < 128


def find_frame(dark: np.ndarray) -> dict:
    """找绘图区外框（上/下/左/右四条长直线）。

    判据：某一行/列的暗像素占该方向长度的比例 > 0.4。
    取最外侧的两条——面板里可能还有网格线，外侧那两条才是轴框。
    """
    h, w = dark.shape
    rows = dark.sum(axis=1) / max(1, w)
    cols = dark.sum(axis=0) / max(1, h)
    yr = np.where(rows > 0.4)[0]
    xr = np.where(cols > 0.4)[0]
    if len(yr) < 2 or len(xr) < 2:
        raise SystemExit("找不到绘图区外框（图太小或被裁掉了？）")
    return {"top": int(yr[0]), "bottom": int(yr[-1]),
            "left": int(xr[0]), "right": int(xr[-1])}


def _runs(mask_1d, gap: int = 2, min_len: int = 1):
    out, s, prev = [], None, None
    for i, v in enumerate(mask_1d):
        if v:
            if s is None:
                s = i
            elif i - prev > gap:
                out.append((s, prev))
                s = i
            prev = i
    if s is not None:
        out.append((s, prev))
    return [(a, b) for a, b in out if b - a + 1 >= min_len]


def measure_axis(dark: np.ndarray, frame: dict, axis: str) -> dict:
    """量一条轴的刻度。

    `axis='y'`  → 量左边框外侧/内侧（刻度垂直于竖轴，沿行方向成组）
    `axis='x'`  → 量下边框外侧/内侧（同上，沿列方向成组）
    """
    h, w = dark.shape

    def snap(fixed, lo, hi, vertical):
        """把轴框位置吸附到**真正最暗的那一列/行**上。

        为什么需要：`profile.json` 的面板矩形是 `inspect_ref` 量的，与像素级
        真实帧线可能差 1–3 px。差 2 px 时"从 frame+3 起取带"仍落在轴体上，
        于是整条轴被当成一根贯穿全高的假刻度（实测：传 --profile 直接返回 0 根）。
        """
        best, best_frac = fixed, -1.0
        for delta in range(-4, 9):
            pos = fixed + delta
            if vertical:
                if not (0 <= pos < w):
                    continue
                frac = dark[lo:hi, pos].mean()
            else:
                if not (0 <= pos < h):
                    continue
                frac = dark[pos, lo:hi].mean()
            if frac > best_frac:
                best, best_frac = pos, frac
        return best

    def spine_w(major_from, major_to, fixed, vertical):
        """轴体本身有多宽。

        必须量出来：轴框线通常 2–6 px，直接从 `frame+3` 开始取带会把轴体算成刻度，
        于是"每一行都有墨迹"，最后得到 1 根贯穿全高的假刻度（第一版就栽在这）。
        """
        n = 0
        while n < 12:
            if vertical:
                col = fixed + n
                if col >= w:
                    break
                frac = dark[major_from:major_to, col].mean()
            else:
                row = fixed + n
                if row >= h:
                    break
                frac = dark[row, major_from:major_to].mean()
            if frac < 0.8:
                break
            n += 1
        return max(1, n)

    if axis == "y":
        lo, hi = frame["top"] + 2, frame["bottom"] - 2
        x0 = snap(frame["left"], lo, hi, True)
        sw = spine_w(lo, hi, x0, True)
        spine = sw
        in_band = dark[lo:hi, x0 + sw + 1: x0 + sw + 1 + MAX_TICK]
        out_band = dark[lo:hi, max(0, x0 - MAX_TICK - 1): max(1, x0 - 1)]
        groups_in = _runs(in_band.any(axis=1))
        groups_out = _runs(out_band.any(axis=1))
        off = lo
    else:
        lo, hi = frame["left"] + 2, frame["right"] - 2
        y0 = snap(frame["bottom"], lo, hi, False)
        sw = spine_w(lo, hi, y0, False)
        # **底轴的方向是反的**：朝内 = 向上（帧线之上），朝外 = 向下。
        # 第一版把这里和左轴写成同一套，x 轴的内外正好读反（自检才发现）。
        spine = sw
        in_band = dark[max(0, y0 - sw - MAX_TICK): max(1, y0 - sw), lo:hi].T
        out_band = dark[y0 + 1: y0 + 1 + MAX_TICK, lo:hi].T
        groups_in = _runs(in_band.any(axis=1))
        groups_out = _runs(out_band.any(axis=1))
        off = lo

    def clean(groups, band):
        """剔掉"宽"的连通段：数据线是横穿整幅的，刻度的行高只有几个像素。"""
        out = []
        for a, b in groups:
            height = b - a + 1
            seg = band[a:b + 1]
            cols = np.where(seg.any(axis=0))[0]
            if len(cols) == 0:
                continue
            length = int(cols.max() - cols.min() + 1)
            # 轴框两端的拐角会形成"看起来像刻度"的短段，剔掉
            if (a < 3 or b > len(band) - 4):
                continue
            if height <= 12 and length <= MAX_TICK:
                out.append({"pos": (a + b) / 2.0, "len": length, "h": height})
        return out

    gi, go = clean(groups_in, in_band), clean(groups_out, out_band)
    n_in, n_out = len(gi), len(go)
    if n_in > n_out:
        direction, n, lens = "in", n_in, [t["len"] for t in gi]
    elif n_out > n_in:
        direction, n, lens = "out", n_out, [t["len"] for t in go]
    elif n_in:
        direction, n, lens = "both", n_in, [t["len"] for t in gi]
    else:
        direction, n, lens = "none", 0, []
    used = gi if direction in ("in", "both") else go
    return {"direction": direction, "count": n, "spine_px": int(spine),
            "length_px": int(round(float(np.median(lens)))) if lens else 0,
            "length_spread": (int(min(lens)), int(max(lens))) if lens else (0, 0),
            "inward": n_in, "outward": n_out,
            "positions_px": [round(t["pos"] + off, 1) for t in used]}


def frame_edges(dark: np.ndarray, frame: dict) -> dict:
    """四条边到底有没有线。

    **为什么必须量**：Origin 默认画的是四边框，但很多期刊图只要左下 L 形。
    反过来，如果哪天默认变了（或有人关了框），我们的"看起来对"就会静默错。
    所以把四边当成可量测的属性，而不是假设。
    """
    h, w = dark.shape
    out = {}
    for side, pos, horiz in (("top", frame["top"], True),
                             ("bottom", frame["bottom"], True),
                             ("left", frame["left"], False),
                             ("right", frame["right"], False)):
        if horiz:
            row = dark[pos, frame["left"]:frame["right"] + 1]
            out[side] = bool(len(row) and row.mean() > 0.8)
        else:
            col = dark[frame["top"]:frame["bottom"] + 1, pos]
            out[side] = bool(len(col) and col.mean() > 0.8)
    return out


def solve(png: str, profile: str = "") -> dict:
    dark = _dark(png)
    frame = find_frame(dark)
    if profile and os.path.isfile(profile):
        prof = json.load(open(profile, encoding="utf-8"))
        pans = (prof.get("measured") or {}).get("panels") or []
        if pans:
            p = pans[0]
            frame = {"left": int(p["left"]), "top": int(p["top"]),
                     "right": int(p["right"]), "bottom": int(p["bottom"])}
    return {"image": os.path.basename(png), "shape": list(dark.shape), "frame": frame,
            "frame_edges": frame_edges(dark, frame),
            "y": measure_axis(dark, frame, "y"),
            "x": measure_axis(dark, frame, "x")}


def selftest() -> int:
    """合成一张已知答案的图：左轴 5 根朝内刻度、长 10 px；下轴 4 根朝外、长 8 px。"""
    W, H = 400, 300
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    box = (60, 30, 360, 250)
    d.rectangle(box, outline=0, width=2)
    want_y = [60, 100, 140, 180, 220]
    for y in want_y:
        d.line([(box[0], y), (box[0] + 10, y)], fill=0, width=2)
    want_x = [110, 180, 250, 320]
    for x in want_x:
        d.line([(x, box[3]), (x, box[3] - 8)], fill=0, width=2)   # 朝内（向上）
    arr = np.asarray(im)
    dark = arr < 128
    frame = find_frame(dark)
    y = measure_axis(dark, frame, "y")
    x = measure_axis(dark, frame, "x")
    ok = (y["direction"] == "in" and y["count"] == 5 and abs(y["length_px"] - 10) <= 3
          and x["direction"] == "in" and x["count"] == 4 and abs(x["length_px"] - 8) <= 3)
    print("自检：y=%s / x=%s" % (
        (y["direction"], y["count"], y["length_px"]),
        (x["direction"], x["count"], x["length_px"])))
    print("期望：y=(in,5,10) / x=(in,4,8) → %s" % ("通过" if ok else "**失败**"))
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="量参考图的刻度线几何")
    ap.add_argument("png", nargs="?", help="参考图")
    ap.add_argument("--profile", default="", help="可选：用 profile.json 的面板矩形，避免外框检测误差")
    ap.add_argument("--out", default="", help="输出 ticks.json")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)

    if a.selftest:
        return selftest()
    if not a.png:
        ap.error("需要一张参考图（或用 --selftest）")

    r = solve(a.png, a.profile)
    for ax in ("y", "x"):
        m = r[ax]
        print("%s 轴：%s / %d 根 / 长 %d px（范围 %s）/ 内 %d 外 %d"
              % (ax.upper(), {"in": "朝内", "out": "朝外", "both": "两侧", "none": "无"}[m["direction"]],
                 m["count"], m["length_px"], m["length_spread"],
                 m["inward"], m["outward"]))
    e = r["frame_edges"]
    print("边框：%s（上%s 下%s 左%s 右%s）"
          % ("四边" if all(e.values()) else "缺边",
             "有" if e["top"] else "无", "有" if e["bottom"] else "无",
             "有" if e["left"] else "无", "有" if e["right"] else "无"))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
        print("写入", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
