# -*- coding: utf-8 -*-
"""check_animatable —— 这个 .opju 能不能直接做逐帧动画？缺什么？

输入是 `opju_probe.py` 产出的 JSON。输出三档：

  ok    —— 可以直接进 `frame_render.py`
  warn  —— 能渲，但会失真或有手工风险（会在报告里写清"哪一帧会出什么现象"）
  block —— 必须先回 Origin 改结构；硬渲出来的帧会在中途出现悬空数字/曲线跳变

判据就是 `workflows/animate.md` 里那 5 条契约。**不要跳过本脚本直接渲帧**：
它的价值在于提前把"哪张表、哪几列"指出来，而不是渲完 125 帧才发现不对。

用法
----
    python check_animatable.py probe.json
    python check_animatable.py probe.json --out cfg.json --nframes 125 --graph Graph2

`--out` 会按探测结果生成一份**起步配置**（曲线 / 标记点 / 引线 / 文本的候选填好），
之后只需要人工改列号与 reveal 时刻。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OK, WARN, BLOCK = "ok", "warn", "block"
MARK = {OK: "[ok]   ", WARN: "[warn] ", BLOCK: "[block]"}

# Origin 的保留列名：拿来当列名后，设轴范围会把曲线静默重绑定成 y=x
RESERVED = {"x", "y", "a", "b", "c", "d"}


def _num_cols(book: dict) -> list:
    """挑出"像数据"的列：有长度、有数值、最大值不是 None。"""
    out = []
    for c in book.get("cols", []):
        if c.get("max") is None or not c.get("len"):
            continue
        out.append(c)
    return out


def _groups(n: int, k: int) -> bool:
    return n > 0 and n % k == 0


def analyse(probe: dict, nframes: int = 0, graph: str = "") -> dict:
    items = []

    def add(key, status, detail, fix=""):
        items.append({"key": key, "status": status, "detail": detail, "fix": fix})

    graphs = probe.get("graphs") or {}
    books = probe.get("books") or {}

    # ---- 契约 0：有没有图、图里有没有 plot ------------------------------
    gname = graph or (sorted(graphs)[0] if graphs else "")
    g = graphs.get(gname)
    if not g:
        add("graph", BLOCK, "工程里没有图对象（或 --graph 给错）：%s" % (sorted(graphs) or "无"),
            "确认 .opju 里有 Graph；纯工作表不能做动画")
        return {"items": items, "graph": gname, "config": None}
    plots = []
    for ln, L in (g.get("layers") or {}).items():
        plots += [p for p in (L.get("plots") or [])]
    if not plots:
        add("graph", BLOCK, "图 %s 里 0 个 plot" % gname,
            "先把曲线画到图上；空图帧帧相同，没有动画可言")
    else:
        add("graph", OK, "图 %s：%d 层 / %d 个 plot" % (gname, len(g.get("layers") or {}), len(plots)))

    # ---- 契约 1：曲线列名不是保留名，且有 long name --------------------
    data_books = {n: b for n, b in books.items() if _num_cols(b)}
    if not data_books:
        add("curves", BLOCK, "没有可当曲线的数值列", "把数据放进工作表")
    reserved_hits, unnamed, candidates = [], [], []
    for bn, b in data_books.items():
        for c in _num_cols(b):
            # "?" 是探针读失败时的兜底值，等同于没有名字
            ln = (c.get("long_name") or "").strip()
            if ln == "?":
                ln = ""
            if ln.lower() in RESERVED:
                reserved_hits.append("%s.%s" % (bn, ln))
            if not ln:
                unnamed.append("%s[%d]" % (bn, c["index"]))
            candidates.append({"book": bn, "col": c["index"], "label": ln or ("col%d" % c["index"]),
                               "len": c.get("len"), "max": c.get("max"),
                               "argmax": c.get("argmax")})
    if reserved_hits:
        add("curves.names", BLOCK, "列名用了 Origin 保留名：%s" % ", ".join(reserved_hits),
            '改名（例如 t / v1..v4）。否则一设轴范围曲线会被重绑定成 y=x，全程不报错')
    elif unnamed:
        add("curves.names", WARN, "%d 列没有 long name（表格里只能显示 colN）" % len(unnamed),
            "给每列写 long name：L1/L2/…，config 的 labels 才有意义")
    else:
        add("curves.names", OK, "所有数值列都有 long name，且不是保留名")

    # 只拿"曲线列"算长度：标记点表/引线表本来就很短，混进来会误报 block
    main_len = max((c["len"] for c in candidates), default=0)
    curve_cols = [c for c in candidates if c["len"] == main_len]
    minlen = min((c["len"] for c in curve_cols), default=0)
    if nframes and minlen and minlen < nframes:
        add("curves.length", BLOCK, "最短的列只有 %d 行 < nframes=%d" % (minlen, nframes),
            "降低 nframes，或先把数据补齐；否则后面每帧都会越界")
    elif minlen:
        add("curves.length", OK, "最短列 %d 行" % minlen)

    # ---- 契约 2/3：标记点表与引线表 -------------------------------------
    # 判据：行数远小于主数据、但列数是 3 或 4 的整数倍（每组 x/y[/z]），或整列大量 0/NaN。
    trail_like, guide_like = [], []
    for bn, b in data_books.items():
        cols = _num_cols(b)
        lens = {c["len"] for c in cols}
        if len(lens) != 1:
            continue
        L = cols[0]["len"]
        if L == main_len:
            continue
        # 每曲线一组 x/y（2 列）或 x/y/z（3 列）→ 标记点表
        if _groups(len(cols), 2) or _groups(len(cols), 4):
            trail_like.append("%s（%d 列 × %d 行）" % (bn, len(cols), L))
        # 每组 3 列（竖线 x/y + 标签列）→ 引线表
        if _groups(len(cols), 3) and L <= max(12, main_len // 2):
            guide_like.append("%s（%d 列 × %d 行）" % (bn, len(cols), L))
    if trail_like:
        add("trails", OK, "候选标记点表：%s" % "; ".join(trail_like),
            "确认列分组（每组 x/y[/z]）后填进 config.trails")
    else:
        add("trails", WARN, "没找到明显的标记点表（每组 3 或 4 列的短表）",
            "没有也能做动画，只是做不出\"标点沿曲线移动\"；需要的话回 Origin 加一张表")
    if guide_like:
        add("guides", OK, "候选引线表：%s" % "; ".join(guide_like),
            "确认每组列号与 reveal 时刻后填进 config.guides")
    else:
        add("guides", WARN, "没找到明显的峰值引线表（3 列一组的极短表）", "同上，可不做")

    # ---- 契约 4：文字是独立对象，不是数据标签 ---------------------------
    objs = []
    for ln, L in (g.get("layers") or {}).items():
        for o in (L.get("objects") or []):
            objs.append((ln, o))
    with_text = [(ln, o) for ln, o in objs if (o.get("text") or "").strip()]
    if with_text:
        add("texts", OK, "图上 %d 个非空文本对象，可按时段显隐" % len(with_text),
            "把需要延时的名字填进 config.texts；reveal 可从文本里的 (数字) 自动解析")
    else:
        add("texts", WARN, "图上没有文本对象（或都是空串）",
            "如果原图里的数字是**数据标签**，数据一清零它就会消失；"
            "要做\"峰值数字延时出现\"必须改成独立 Text 对象")

    # ---- 契约 5：末帧能否还原 ------------------------------------------
    add("final", OK, "逐帧用 NaN 截断，不依赖 wks.nrows → 末帧可完全还原",
        "前提：frame_render.py 的 restore_final=true（默认）")

    # ---- 生成起步配置 ---------------------------------------------------
    cfg = None
    if candidates:
        order = [c["label"] for c in candidates]
        cfg = {
            "_comment": "由 check_animatable.py 生成的起步配置。列号与 reveal 时刻需要人工核对。",
            "opju": "source.opju", "work_copy": "out/_anim_src.opju", "graph": gname,
            "frames_dir": "out/frames", "series_out": "out/series.json",
            "width": 1500, "nframes": nframes or 125,
            "label_order": order,
            "curves": [{"book": candidates[0]["book"],
                        "cols": [c["col"] for c in candidates if c["book"] == candidates[0]["book"]],
                        "labels": [c["label"] for c in candidates if c["book"] == candidates[0]["book"]]}],
            "trails": [], "guides": [],
            "texts": [{"name": o.get("name"), "layer": int(ln)} for ln, o in with_text],
            "restore_final": True,
            "test_frames": [0, (nframes or 125) // 4, (nframes or 125) // 2, (nframes or 125) - 1],
            "out_dir": "out/video",
            "right": {"frames_dir": "out/frames", "pattern": "f%03d.png", "crop": "auto"},
            "content_height": 900, "gap": 36,
            "table": {"enabled": False},
            "series_file": "out/series.json",
            "duration_ms": 130, "hold_frames": 10,
            "gif_width": 900, "gif_colors": 160,
            "make_mp4": True, "make_gif": True,
            "mp4_name": "animation.mp4", "gif_name": "animation.gif",
            "keep_frames": False,
        }
        # 曲线的首帧峰值时刻可以当 reveal 的提示
        peaks = {c["label"]: c.get("argmax") for c in candidates}
        cfg["_peaks"] = peaks
    return {"items": items, "graph": gname, "config": cfg, "plots": plots}


def report(res, quiet=False) -> int:
    n_b = sum(1 for i in res["items"] if i["status"] == BLOCK)
    n_w = sum(1 for i in res["items"] if i["status"] == WARN)
    verdict = "block" if n_b else ("warn" if n_w else "ok")
    if not quiet:
        print("可动画性检查 · 图 %s" % res["graph"])
        print("=" * 66)
        for i in res["items"]:
            print("%s %-14s %s" % (MARK[i["status"]], i["key"], i["detail"]))
            if i["fix"] and i["status"] != OK:
                print("       → %s" % i["fix"])
        print("=" * 66)
        msg = {"ok": "可以直接渲帧",
               "warn": "能渲，但会失真，先看上面的 warn",
               "block": "先回 Origin 改结构，别硬渲"}[verdict]
        print("结论：%s（block %d / warn %d）" % (msg, n_b, n_w))
    return {"ok": 0, "warn": 0, "block": 2}[verdict]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="检查 .opju 能否做逐帧动画（读 opju_probe.py 的输出）")
    ap.add_argument("probe", help="opju_probe.py 产出的 JSON")
    ap.add_argument("--graph", default="", help="图名（默认取第一个）")
    ap.add_argument("--nframes", type=int, default=0)
    ap.add_argument("--out", default="", help="输出起步配置 JSON")
    a = ap.parse_args(argv)

    probe = json.load(open(a.probe, encoding="utf-8"))
    res = analyse(probe, a.nframes, a.graph)
    rc = report(res)
    if a.out and res["config"]:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res["config"], f, ensure_ascii=False, indent=2)
        print("起步配置写入", a.out, "（列号需人工核对）")
    return rc


if __name__ == "__main__":
    sys.exit(main())
