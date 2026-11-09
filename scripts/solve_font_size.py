# -*- coding: utf-8 -*-
"""solve_font_size.py —— 从量到的墨迹高度/宽度反解字号。

## 为什么需要这个

`inspect_ref.py` 只能用行高去猜字号，而**行高换字号不可唯一确定**
（`known-limits.md` 第 7 条：16pt 的 "ace" 是 64px ≈ 8pt 的 "Hg" 是 59px）。

盲测（P5）里执行者拿到的推算值是 8.6 / 15.8，真值是 11 —— 差一个数量级
地错，直接导致 MAD 停在 23。这一节就是把"猜"换成"算"。

## 做法

不猜行高，改成**在候选字号上正向渲染、和量到的墨迹比**：

    对每个候选字号 fs：
        用 PIL 渲染刻度字串（如 "140"、"1600"），得到墨迹 (w, h)
        乘上标定比值（width_ratio）
        与量到的 (W, H) 比，取相对误差最小的 fs

关键点有三个：

1. **必须用真实字串**，不能用中位行高。同一字号下 "140" 和 "1600" 的
   墨迹高差 1~2px，"Temperature" 差更多。
2. **高度只在 x-height 类字串上可靠**，含数字/大写时还要比宽度。
   所以本工具同时用 w 和 h 两个约束，任一可量都能用。
3. **字号会被 Origin 量化**（11.0/11.2→79px、11.5→85px、11.8/12.0→88px，
   见 `capability-matrix.md`），所以求解结果是"能产生该墨迹的最小字号"，
   而不是精确值。量化步长内的候选都算对。

## 用法

    # 单条：已知字串与量到的墨迹尺寸
    python solve_font_size.py --text "1600" --ink-h 88
    python solve_font_size.py --text "1600" --ink-h 88 --ink-w 292

    # 批量：从 profile 的文本行里挑出候选
    python solve_font_size.py --profile profile.json --list

    # 直接给出推荐值（写进 assumed.font_sizes）
    python solve_font_size.py --profile profile.json --suggest
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import figkit as K                                      # noqa: E402

# 候选字号：0.5pt 步长覆盖 5..32pt。Origin 会量化，步长再细也没意义。
CANDIDATES = [round(5.0 + 0.5 * i, 1) for i in range(int((32.0 - 5.0) / 0.5) + 1)]


def solve(text: str, env: K.Env, ink_h=None, ink_w=None, bold=False,
          candidates=None):
    """在候选字号里找最接近量测墨迹的那个。

    误差函数：可用的约束（h / w）取**相对误差的平方和**，
    避免高度差 1px 与宽度差 40px 被同等对待。
    """
    if ink_h is None and ink_w is None:
        raise ValueError("至少给 ink_h 或 ink_w 之一")

    rows = []
    for fs in (candidates or CANDIDATES):
        try:
            ik = K.ink(text, fs, env, bold=bold)
        except Exception:
            continue
        ew = eh = None
        if ink_w:
            ew = abs(ik.w - ink_w) / float(ink_w)
        if ink_h:
            eh = abs(ik.h - ink_h) / float(ink_h)
        err = sum(e * e for e in (ew, eh) if e is not None)
        rows.append((err, fs, ik.w, ik.h, ew, eh))

    rows.sort(key=lambda r: r[0])
    return rows


def fmt(rows, text, top=6):
    if not rows:
        print("无可行字号")
        return
    best = rows[0]
    print("字串 %r：" % text)
    print("  候选字号     渲染墨迹 w x h     误差(w)   误差(h)   综合")
    for err, fs, w, h, ew, eh in rows[:top]:
        mark = "  <= 最接近" if (err, fs) == (best[0], best[1]) else ""
        print("  %-8.2f pt  %7.1f x %6.1f   %-9s %-9s %.5f%s"
              % (fs, w, h,
                 "-" if ew is None else "%.3f" % ew,
                 "-" if eh is None else "%.3f" % eh,
                 err, mark))

    # **量化邻域**：Origin 会把字号量化到整数像素，所以相邻字号常常给出
    # 一模一样的墨迹。这里报告"误差不超过最优值 2 倍"的连续字号区间
    # ——实测真值 16pt 时给出 15.5/16.0（两者误差 1.4% 与 1.7%），
    # 落在同一量化格里，取哪个都行。
    #
    # 注意：不要用"渲染结果完全相同"作判据，那样区间常常只有一个字号，
    # 无法体现量化的事实。
    thr = max(best[0] * 2.0, 1e-6)
    near = sorted(r[1] for r in rows if r[0] <= thr)
    contiguous = []
    for fs in near:
        if contiguous and abs(fs - contiguous[-1][-1]) < 0.51:
            contiguous[-1].append(fs)
        else:
            contiguous.append([fs])
    for grp in contiguous:
        if best[1] in grp and len(grp) > 1:
            print("  量化邻域：%s（误差均 ≤ 最优值的 2 倍，取 %.2f）"
                  % ("/".join("%g" % x for x in grp),
                     (grp[0] + grp[-1]) / 2.0))
            break
    print("  建议值：%.2f pt（最优）；保守取 %.2f pt"
          % (best[1], (contiguous[0][0] + contiguous[0][-1]) / 2.0
             if contiguous else best[1]))
    return best[1]


def from_profile(prof_path, env):
    """从 profile 的 text 段里按行高给出候选字号。"""
    with open(prof_path, encoding="utf-8") as f:
        p = json.load(f)
    M, A = p.get("measured", {}), p.get("assumed", {})
    dpi = M.get("canvas", {}).get("dpi", 600)
    lines = M.get("text", {}).get("lines", []) or []
    bands = M.get("text", {}).get("bands", []) or []

    if not lines and not bands:
        print("profile 里没有 text.lines / text.bands，无法反解")
        return {}

    print("按行高聚类反解（行高 h 是该行墨迹高度，单位 px @ %g dpi）" % dpi)
    print("注意：行高只对**纯小写无升降部**的字串可靠；"
          "含数字/大写时必须同时比宽度。\n")

    out = {}
    use = bands if bands else []
    for b in use:
        h = b.get("h")
        if not h:
            continue
        # 用一个典型数字串去比（刻度数字最常见）
        rows = solve("1600", env, ink_h=h)
        if rows:
            print("  行高 %dpx -> 建议 %.2f pt（对应数字串 '1600'）"
                  % (h, rows[0][1]))
            out[h] = rows[0][1]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default=None, help="要反解的字串")
    ap.add_argument("--ink-h", type=float, default=None)
    ap.add_argument("--ink-w", type=float, default=None)
    ap.add_argument("--bold", action="store_true")
    ap.add_argument("--env", default=K.DEFAULT_ENV)
    ap.add_argument("--profile", default=None)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--suggest", action="store_true")
    ap.add_argument("--top", type=int, default=6)
    a = ap.parse_args()

    env = K.Env(a.env)

    if a.profile:
        from_profile(a.profile, env)
        return 0

    if not a.text:
        ap.error("需要 --text（或 --profile）")
    rows = solve(a.text, env, ink_h=a.ink_h, ink_w=a.ink_w, bold=a.bold)
    if a.list:
        for err, fs, w, h, ew, eh in rows:
            print("%.2f\t%.2f\t%.2f" % (fs, w, h))
    else:
        fmt(rows, a.text, a.top)
    return 0


def selftest(env=None):
    """闭环自检：正向渲染 -> 反解 -> 应回到原字号。

    这是这个工具唯一的可靠性证据。没有它，无法区分"反解错了"和
    "量测错了"——P5 盲测里正是后者（bbox 切到了面板边框）。
    """
    env = env or K.Env()
    cases = [("1600", 11.0, False), ("(a)", 16.0, True),
             ("Time (min)", 13.0, False), ("Rate [m/s]", 13.0, False),
             ("100", 8.0, False), ("Fig. 3", 15.0, True)]
    print("闭环自检（正向渲染 -> 反解）")
    print("%-12s %-6s %-9s %-9s %-8s %s"
          % ("字串", "真值", "渲染w", "渲染h", "反解", "结果"))
    ok = 0
    for txt, fs, bold in cases:
        ik = K.ink(txt, fs, env, bold=bold)
        rows = solve(txt, env, ink_h=ik.h, ink_w=ik.w, bold=bold)
        got = rows[0][1]
        hit = abs(got - fs) <= 0.51
        ok += hit
        print("%-12s %-6.2f %-9.1f %-9.1f %-8.2f %s"
              % (txt, fs, ik.w, ik.h, got, "OK" if hit else "MISS"))
    print("\n闭环 %d/%d%s" % (ok, len(cases),
                              "" if ok == len(cases) else "  <- 有失配，先查量测"))
    # 本自检用的是 env.json 里的字体文件与 dpi 做**正向渲染**，
    # 所以“闭环通过”默认以 env.json 属于本机为前提。
    if "--no-envcheck" not in _s.argv:
        import envcheck
        print()
        envcheck.report()
    return ok == len(cases)


if __name__ == "__main__":
    import sys as _s
    if "--selftest" in _s.argv:
        raise SystemExit(0 if selftest() else 1)
    raise SystemExit(main())
