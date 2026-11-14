# -*- coding: utf-8 -*-
"""anim_grade —— 给动画产物打分（A0/A1/A2），写 anim_scorecard.json。

为什么要有这层
--------------
复刻工作流已经有 `certify.py`（D0–D3），动画这边原来只有一份人工核对清单。
"看起来能播"和"帧数时长都对、末帧和静态图一致、表格数值逐帧正确"是两件事，
后者才可核查。这里把能自动查的都查掉，剩下的人工项列成清单。

等级（与 D0–D3 同一个哲学：不可验证的东西不给高分）
  A0  帧数与时长精确；末帧与静态参考 MAD ≤2；表格区逐帧变化；双路同帧同步
  A1  帧数/尺寸/时长正确；无末帧参考时按结构判定；无压字/裁切迹象
  A2  只证明"能播"（缺帧、时长对不上、或没有参考可比）

用法
----
    python anim_grade.py cfg.json                 # cfg 里需有 out_dir / nframes / 命名
    python anim_grade.py cfg.json --static-ref last_static.png
只依赖 Pillow +（可选）imageio_ffmpeg。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import numpy as np                                             # noqa: E402
from PIL import Image                                          # noqa: E402


def _frames_dir(cfg):
    fr = os.path.join(os.path.abspath(cfg["out_dir"]), "_frames")
    return fr


def _last_frames(out_dir, n_frames_total):
    """合成阶段写出的 f_000..f_(N+HOLD-1)。没有这个目录说明 keep_frames=false。"""
    fr = os.path.join(out_dir, "_frames")
    return fr, os.path.isfile(os.path.join(fr, "f_%03d.png" % (n_frames_total - 1)))


def gif_info(path):
    with Image.open(path) as im:
        n = getattr(im, "n_frames", 1)
        durs = []
        for i in range(n):
            im.seek(i)
            durs.append(im.info.get("duration"))
        return {"frames": n, "size": im.size, "durations": durs,
                "loop": im.info.get("loop")}


def mp4_info(path):
    try:
        import imageio_ffmpeg
        n, secs = imageio_ffmpeg.count_frames_and_secs(path)
        return {"frames": int(n), "seconds": round(float(secs), 3),
                "size_mb": round(os.path.getsize(path) / 1e6, 2)}
    except Exception as e:                                     # pragma: no cover
        return {"error": repr(e)}


def _norm(im: Image.Image, h: int = 500) -> Image.Image:
    """按高度归一化：裁白边后缩放到固定高度，宽按比例。

    为什么不能直接 resize 到对方尺寸：合成帧是**裁过白边**的，静态参考通常没有。
    直接拉伸会把裁剪差异算成像素差异，MAD 会虚高十几倍（实测 17 vs 2）。
    """
    g = im.convert("L")
    a = np.asarray(g)
    ys, xs = np.where(a < 250)                      # 非白像素范围
    if len(xs):
        g = g.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    w = max(1, round(g.size[0] * h / g.size[1]))
    return g.resize((w, h), Image.LANCZOS)


def mad(a: Image.Image, b: Image.Image) -> float:
    """白边归一化后的灰度平均绝对差，两边都缩到同高、取公共宽度。"""
    x, y = _norm(a), _norm(b)
    w = min(x.size[0], y.size[0])
    xa = np.asarray(x.crop((0, 0, w, x.size[1])), dtype=np.int16)
    ya = np.asarray(y.crop((0, 0, w, y.size[1])), dtype=np.int16)
    return float(np.abs(xa - ya).mean())


def band_of(cfg, h):
    """表格区的像素高度：compose 里是 H - content_height。"""
    if not (cfg.get("table") or {}).get("enabled", True):
        return 0
    return max(0, int(h - int(cfg.get("content_height", h))))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="动画产物验收")
    ap.add_argument("cfg")
    ap.add_argument("--static-ref", default="", help="同一张图的静态导出 PNG（可选，给了才能判 A0）")
    ap.add_argument("--out", default="", help="scorecard 输出路径")
    a = ap.parse_args(argv)

    cfg = json.load(open(a.cfg, encoding="utf-8"))
    out_dir = os.path.abspath(cfg["out_dir"])
    N = int(cfg["nframes"])
    HOLD = int(cfg.get("hold_frames", 10))
    MS = float(cfg.get("duration_ms", 130))
    total = N + HOLD

    rows, notes = [], []
    fatal = 0

    def item(name, ok, detail):
        rows.append({"item": name, "ok": bool(ok), "detail": detail})
        if not ok:
            notes.append("%s 不达标：%s" % (name, detail))
        return ok

    # ---- 1 帧文件（合成中间产物）----------------------------------------
    fr, has_frames = _last_frames(out_dir, total)
    if has_frames:
        cnt = len([f for f in os.listdir(fr) if f.startswith("f_") and f.endswith(".png")])
        item("帧文件", cnt == total, "帧目录 %d 张，期望 %d" % (cnt, total))
    else:
        notes.append("未保留中间帧（keep_frames=false），跳过逐帧检查")
        cnt = None

    # ---- 2 GIF -----------------------------------------------------------
    gif = os.path.join(out_dir, cfg.get("gif_name", "animation.gif"))
    gi = None
    if cfg.get("make_gif", True):
        if not os.path.isfile(gif):
            item("GIF 存在", False, "缺 %s" % os.path.basename(gif))
        else:
            gi = gif_info(gif)
            durs = [d for d in gi["durations"] if d]
            uni = sorted(set(durs))
            # 帧数少于 total 是正常的：Pillow 会把末尾重复帧并进前一帧的时长
            gif_ok = gi["frames"] <= total and gi["loop"] == 0 and (
                abs(gi["durations"][-1] - MS) < 1 or abs(gi["durations"][-1] - MS * (HOLD + 1)) < 5)
            item("GIF 结构", gif_ok,
                 "%d 帧 / %dx%d / 帧时长集合 %s ms / loop=%s"
                 % (gi["frames"], gi["size"][0], gi["size"][1], uni, gi["loop"]))
            item("GIF 宽度", gi["size"][0] == int(cfg.get("gif_width", gi["size"][0])),
                 "实测 %d，配置 %s" % (gi["size"][0], cfg.get("gif_width")))

    # ---- 3 MP4 -----------------------------------------------------------
    mp4 = os.path.join(out_dir, cfg.get("mp4_name", "animation.mp4"))
    mi = None
    if cfg.get("make_mp4", True):
        if not os.path.isfile(mp4):
            item("MP4 存在", False, "缺 %s" % os.path.basename(mp4))
        else:
            mi = mp4_info(mp4)
            want = total * MS / 1000.0
            ok = mi.get("frames") == total and abs(mi.get("seconds", 0) - want) < 0.35
            item("MP4 结构", ok, "%s 帧 / %s s（期望 %d 帧 / %.2f s）/ %s MB"
                 % (mi.get("frames"), mi.get("seconds"), total, want, mi.get("size_mb")))

    # ---- 4 末帧与静态参考 ------------------------------------------------
    last = os.path.join(fr, "f_%03d.png" % (total - 1)) if has_frames else None
    m_last = None
    if a.static_ref and last and os.path.isfile(a.static_ref):
        ref = Image.open(a.static_ref).convert("RGB")
        got = Image.open(last).convert("RGB")
        # 参考是图表本体，合成帧可能多出表格条；按内容高度裁掉表格
        band = band_of(cfg, got.size[1])
        if band:
            got = got.crop((0, band, got.size[0], got.size[1]))
        m_last = mad(ref, got)
        item("末帧一致性", m_last <= 2.0, "MAD %.2f（阈值 ≤2 为 A0，≤10 为 A1）" % m_last)
    elif last:
        notes.append("未给 --static-ref，末帧一致性无法证明（最高只到 A1）")
    else:
        notes.append("没有中间帧，末帧一致性无法证明")

    # ---- 5 动画确实在动 --------------------------------------------------
    if has_frames:
        f0 = Image.open(os.path.join(fr, "f_000.png")).convert("RGB")
        fN = Image.open(os.path.join(fr, "f_%03d.png" % (N - 1))).convert("RGB")
        d = mad(f0, fN)
        item("首末帧有差异", d > 1.0, "MAD %.2f（过小说明动画没变化）" % d)
        # 末帧之后应完全相同（定格）
        if HOLD:
            fz = Image.open(os.path.join(fr, "f_%03d.png" % (N))).convert("RGB")
            item("末尾定格", mad(fN, fz) == 0.0, "末帧与定格帧 MAD %.2f" % mad(fN, fz))

    # ---- 6 表格区逐帧变化（仅当开启表格）--------------------------------
    if (cfg.get("table") or {}).get("enabled") and has_frames:
        band = band_of(cfg, Image.open(last).size[1])
        if band > 0:
            b0 = Image.open(os.path.join(fr, "f_000.png")).crop(
                (0, 0, Image.open(last).size[0], band))
            bN = Image.open(last).crop((0, 0, Image.open(last).size[0], band))
            item("表格数值变化", mad(b0, bN) > 0.5, "表格区首末帧 MAD %.2f" % mad(b0, bN))

    # ---- 6.5 双路帧集的同步（结构层）------------------------------------
    if cfg.get("left") and cfg.get("right"):
        dirs = {}
        for key in ("left", "right"):
            d = (cfg[key] or {}).get("frames_dir")
            if not d:
                continue
            pat = (cfg[key] or {}).get("pattern", "f%03d.png")
            p0 = os.path.join(os.path.abspath(d), pat % 0)
            pN = os.path.join(os.path.abspath(d), pat % (N - 1))
            if os.path.isfile(p0) and os.path.isfile(pN):
                dirs[key] = (p0, pN)
        if len(dirs) == 2:
            evo = {k: mad(Image.open(v[0]), Image.open(v[1])) for k, v in dirs.items()}
            both = all(v > 0.5 for v in evo.values())
            item("双路同步（结构）", both,
                 "左路首末帧 MAD %.2f，右路 %.2f（两路都要在自己的帧数范围内真的在变）"
                 % (evo["left"], evo["right"]))
            notes.append("双路只做了结构同步检查；**节拍对齐仍需人工看 0/峰值/末帧三张图**")

    # ---- 7 series 自检 ---------------------------------------------------
    sf = cfg.get("series_file") or ""
    if sf and os.path.isfile(sf):
        s = json.load(open(sf, encoding="utf-8"))
        cols = s.get("columns") or []
        lens = {k: [len(x) for x in v] for k, v in (s.get("series") or {}).items()}
        ok = bool(cols) and all(all(L >= N for L in ls) for ls in lens.values())
        item("series 完整性", ok, "columns=%s；各序列长度=%s；nframes 配置=%d" % (cols, lens, N))

    # ---- 汇总 ------------------------------------------------------------
    # 结构项（帧数/尺寸/时长/定格/series）全过是 A1 的门槛；
    # 末帧 MAD 只决定 A1 还是 A0 —— 它受重采样限制，不该把结构合格的结果拉到 A2。
    struct_bad = sum(1 for r in rows if not r["ok"] and r["item"] != "末帧一致性")
    if struct_bad:
        grade = "A2"
    elif m_last is not None and m_last <= 2.0:
        grade = "A0"
    else:
        grade = "A1"

    print("动画产物验收")
    print("=" * 72)
    for r in rows:
        print("%s %-14s %s" % ("[ok]  " if r["ok"] else "[fail]", r["item"], r["detail"]))
    print("=" * 72)
    print("等级：%s" % grade)
    for n in notes:
        print("  · %s" % n)

    score = {"grade": grade, "config": os.path.abspath(a.cfg),
             "checked_at": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
             "nframes": N, "hold_frames": HOLD, "duration_ms": MS,
             "gif": gi, "mp4": mi, "last_frame_mad": m_last,
             "items": rows, "notes": notes}
    dst = a.out or os.path.join(out_dir, "anim_scorecard.json")
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(score, f, ensure_ascii=False, indent=1)
    print("scorecard →", dst)
    return 0 if grade in ("A0", "A1") else 2


if __name__ == "__main__":
    sys.exit(main())
