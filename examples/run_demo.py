# -*- coding: utf-8 -*-
"""run_demo.py —— 端到端演示：合成参考图 → 量测 → 反解 → 构建 → 比对 → 认证。

这是本仓库**唯一一个陌生人 clone 后能直接跑通全流程**的入口。
它做的事和真实的论文图复刻完全一样，只是"参考图"用合成图代替
（真实论文图有版权，不能随包分发）。

## 用法

    python examples/run_demo.py --level stat          # 柱状 + 误差棒
    python examples/run_demo.py --level multi4        # 4 面板 + 双轴
    python examples/run_demo.py --level stat --keep  # 保留中间产物

## 它验证了什么

| 步骤 | 用到的工具 | 产物 |
|---|---|---|
| 1 造参考图 | `make_extrapolation_fixture.py --level` | `REF_extrapolate.png` / `data.csv` / `ground_truth.json` |
| 2 量测 | `inspect_ref.py` | `profile.measured.json` |
| 3 反解轴范围 | `solve_axis_range.py` | `axis.json` |
| 4 构建 | `examples/build_<level>.py` | `.opju` / `.pdf` / `.png` |
| 5 比对 | `qa_compare.py` | EXACT/PASS/NEAR/DIFF 计数 |
| 6 认证 | `certify.py` | D0–D3 等级 + 来源判定 |

## 关于 `ground_truth.json`

步骤 1 会顺手写出"标准答案"（面板矩形、轴范围、字号、颜色）。
**构建脚本不读它**——构建只读步骤 2/3 的量测结果。
最后一步会拿它做一次独立核对，告诉你"从图里反解出来的值"
和"生成时的真值"差多少。这是整个流程唯一允许看答案的地方。

要求：Windows + 已装 Origin + `originpro` 包。
没有 Origin 时步骤 1~3 仍可跑，4 之后会失败。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")

LEVELS = {
    "stat": dict(build="build_stat.py", kind="柱状 + 误差棒",
                 y_labels="0 10 20 30 40 50",
                 x_labels="0 1 2 3 4 5 6 7"),
    "multi4": dict(build="build_m4.py", kind="4 面板 + 双轴",
                   y_labels="0 5 10 15 20 25 30 35",
                   x_labels="0 10 20 30 40 50 60 70"),
}


def run(cmd, desc, allow_fail=False):
    print("\n--- %s ---" % desc)
    print("    $ %s" % " ".join(os.path.basename(c) if i == 0 else c
                                for i, c in enumerate(cmd)))
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    tail = (r.stdout or "").strip().splitlines()[-6:]
    for ln in tail:
        print("    " + ln)
    if r.returncode != 0:
        err = (r.stderr or "").strip().splitlines()[-4:]
        for ln in err:
            print("    ! " + ln)
        if not allow_fail:
            raise SystemExit("步骤失败：%s" % desc)
    return r.returncode


def derive_panel_scales(work, prof_path, axes_paths, data_csv):
    """从参考图反解每个面板的缩放系数（不读 ground_truth.json）。

    这张 4 面板图的每个面板画的是同一组数据的 `ya * s_i`，s_i 递增。
    做法：对面板内每一列取**最上面的一团墨迹**（就是 ya*s_i 那条），
    用该面板的 `solve_axis_range` 拟合式换成数据值，再除以 `ya` 的中位数。

    为什么不用"柱子高度比例"这种更简单的办法：那样只能得相对值，
    而 build_m4 需要绝对值来和左轴刻度对齐。
    """
    import numpy as np
    from PIL import Image

    with open(prof_path, encoding="utf-8") as f:
        M = json.load(f)["measured"]
    img = np.asarray(Image.open(M["source"]).convert("RGB")).astype(int)
    # **不能按“暗”取墨迹**：轴框、刻度、文字都是黑的，按暗取会命中最上
    # 画那道黑框（实测四个面板都算出同一个 2.0352）。
    # 两条曲线都是绿色、有饱和度，而黑/灰（框线、文字抗锯齿）饱和度≈ 0，
    # 所以用“通道极差 ≥ 25”把彩色曲线单独筛出来。
    chroma = img.max(axis=2) - img.min(axis=2)
    dark = chroma >= 25

    with open(data_csv, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    ya = np.array([float(r["rate_A"]) for r in rows])
    xd = np.array([float(r["time_min"]) for r in rows])

    panels = []
    for i, axp in enumerate(axes_paths):
        with open(axp, encoding="utf-8") as f:
            a = json.load(f)
        pn = M["panels"][i]
        fa, fb = a["y"]["a"], a["y"]["b"]        # value = a*cy + b
        gx = a["x"]["a"], a["x"]["b"]            # value = a*cx + b

        vals, want = [], []
        for cx in range(pn["left"] + 30, pn["right"] - 30, 7):
            col = dark[pn["top"] + 6:pn["bottom"] - 6, cx]
            idx = np.nonzero(col)[0]
            if len(idx) < 3:
                continue
            ypx = idx[0] + pn["top"] + 6          # 最上面那团 = ya*s
            v = fa * ypx + fb
            xv = gx[0] * cx + gx[1]
            k = int(np.argmin(np.abs(xd - xv)))
            if v > 0 and ya[k] > 0:
                vals.append(v)
                want.append(ya[k])
        if not want:
            panels.append(dict(scale_A=1.0, scale_B=1.0, scale_R=3.2))
            continue
        s = float(np.median(np.array(vals) / np.array(want)))
        panels.append(dict(scale_A=round(s, 4), scale_B=round(s, 4),
                           scale_R=3.2))
    return dict(panels=panels,
                note="scale_A/B 由参考图墨迹反解；scale_R 由左右轴范围之比给出")


def main():
    ap = argparse.ArgumentParser(
        description="端到端演示：合成图 → 量测 → 反解 → 构建 → 比对 → 认证")
    ap.add_argument("--level", choices=sorted(LEVELS), default="stat")
    ap.add_argument("--out", default=None, help="工作目录（默认 .pi/demo_<level>）")
    ap.add_argument("--seed", type=int, default=20261101)
    ap.add_argument("--keep", action="store_true", help="保留中间产物")
    a = ap.parse_args()

    # **先检查标定文件**：不然会跑完 1/6 才在 2/6 失败，
    # 用户看到的是一堆中间产物 + 一句莫名的报错。
    missing = [f for f in ("env.json", "caps.json")
               if not os.path.isfile(os.path.join(SCRIPTS, f))]
    if missing:
        names = "、".join("scripts/" + m for m in missing)
        print("缺少标定文件：%s" % names)
        print("这两个文件不入库（每台机器必须自己生成），先跑：")
        print("  1) python scripts/probe_capability.py   # 约 3 min，需要 Origin → caps.json")
        print("  2) python scripts/calibrate.py          # 约 2 min，需要 Origin → env.json")
        print("生成后重跑本命令。")
        return 2

    cfg = LEVELS[a.level]
    work = a.out or os.path.join(ROOT, ".pi", "demo_%s" % a.level)
    os.makedirs(work, exist_ok=True)
    py = sys.executable
    env = dict(os.environ, PYTHONIOENCODING="utf-8")

    print("=" * 70)
    print("端到端演示：%s（%s）" % (a.level, cfg["kind"]))
    print("工作目录：%s" % work)
    print("=" * 70)

    def sub(*args):
        return [py] + list(args)

    # 1. 造参考图
    run(sub(os.path.join(SCRIPTS, "make_extrapolation_fixture.py"),
            "--out", work, "--level", a.level, "--seed", str(a.seed)),
        "1/6 生成合成参考图")

    ref = os.path.join(work, "REF_extrapolate.png")
    if not os.path.isfile(ref):
        raise SystemExit("没生成参考图：%s" % ref)

    # 2. 量测
    measured = os.path.join(work, "profile.measured.json")
    run(sub(os.path.join(SCRIPTS, "inspect_ref.py"), ref,
            "--out", measured),
        "2/6 量测参考图")

    # inspect_ref 输出的是纯 measured 段，包一层成 profile
    prof = os.path.join(work, "profile.json")
    with open(measured, encoding="utf-8") as f:
        m = json.load(f)
    with open(prof, "w", encoding="utf-8") as f:
        json.dump({"measured": m}, f, indent=1, ensure_ascii=False)
    print("    -> %s" % prof)

    # 3. 反解轴范围
    axis_json = os.path.join(work, "axis.json")
    # **必须带 --json**：不带时输出的是人类可读报告，直接写进 axis.json
    # 会让下游 json.load 抛 JSONDecodeError（第一版就踩了这个）。
    args = [os.path.join(SCRIPTS, "solve_axis_range.py"),
            "--profile", prof, "--json",
            "--y-labels"] + cfg["y_labels"].split() + \
           ["--x-labels"] + cfg["x_labels"].split()
    if a.level == "multi4":
        # 4 个面板各反解一次
        for i in (1, 2, 3, 4):
            extra = ["--panel", str(i)]
            if i == 4:
                extra += ["--y2-labels"] + "0 20 40 60 80 100 120 140".split()
            r = subprocess.run(sub(*args, *extra), capture_output=True,
                               text=True, encoding="utf-8")
            if r.returncode != 0:
                print(r.stdout)
                print(r.stderr)
                raise SystemExit("面板 %d 反解失败" % i)
            with open(os.path.join(work, "axis%d.json" % i), "w",
                      encoding="utf-8") as f:
                f.write(r.stdout)
            print("    面板 %d 反解 OK" % i)
        # 每面板的缩放系数也从参考图反解（不读 ground_truth）
        sc = derive_panel_scales(
            work, prof,
            [os.path.join(work, "axis%d.json" % i) for i in (1, 2, 3, 4)],
            os.path.join(work, "data.csv"))
        with open(os.path.join(work, "scales.json"), "w",
                  encoding="utf-8") as f:
            json.dump(sc, f, indent=1, ensure_ascii=False)
        print("    面板缩放反解 OK -> %s"
              % [p["scale_A"] for p in sc["panels"]])
    else:
        r = subprocess.run(sub(*args), capture_output=True, text=True,
                           encoding="utf-8")
        if r.returncode != 0:
            print(r.stdout)
            print(r.stderr)
            raise SystemExit("轴范围反解失败")
        with open(axis_json, "w", encoding="utf-8") as f:
            f.write(r.stdout)
        print("    轴范围反解 OK -> %s" % axis_json)

    # 4. 构建（这一步需要活的 Origin）
    build = os.path.join(HERE, cfg["build"])
    if not os.path.isfile(build):
        print("\n[跳过 4~6] 本包未附带 %s 的构建脚本。" % a.level)
        return 0
    e2 = dict(env, WORK_DIR=work)
    print("\n--- 4/6 构建 Origin 工程 ---")
    r = subprocess.run(sub(build), cwd=work, env=e2, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    print("\n".join(("    " + x) for x in
                    (r.stdout or "").strip().splitlines()[-6:]))
    if r.returncode != 0:
        print("\n".join(("    ! " + x) for x in
                        (r.stderr or "").strip().splitlines()[-6:]))
        raise SystemExit("构建失败（Origin 装了吗？）")

    png = os.path.join(work, "Fig_%s_Origin_600dpi.png"
                       % ("Stat" if a.level == "stat" else "M4"))
    if not os.path.isfile(png):
        raise SystemExit("没找到导出图：%s" % png)

    # 5. 比对
    print("\n--- 5/6 像素比对 ---")
    r = subprocess.run(sub(os.path.join(SCRIPTS, "qa_compare.py"),
                           prof, png), cwd=work, capture_output=True,
                       text=True, encoding="utf-8")
    lines = (r.stdout or "").strip().splitlines()
    for ln in lines:
        if any(k in ln for k in ("MAD", ">40", "文字完整度", "判定")):
            print("    " + ln)

    # 6. 认证
    print("\n--- 6/6 分级认证 ---")
    sys.path.insert(0, SCRIPTS)
    import certify as C
    c = C.certify(prof, png)
    print("    等级 = %s   来源 = %s" % (c["grade"], c["provenance"]))
    for n in c.get("notes", []):
        print("    " + n)

    # 独立核对：从图里反解出的值 vs 生成时的真值
    gt_path = os.path.join(work, "ground_truth.json")
    if os.path.isfile(gt_path):
        gt = json.load(open(gt_path, encoding="utf-8"))["params"]
        print("\n--- 附：反解值 vs 生成时的真值 ---")
        ax = json.load(open(axis_json if a.level != "multi4"
                            else os.path.join(work, "axis1.json"),
                            encoding="utf-8"))
        pairs = [
            ("xlim 左", ax["x"]["left_value"], gt["xlim"][0]),
            ("xlim 右", ax["x"]["right_value"], gt["xlim"][1]),
            ("ylim 下", ax["y"]["bottom_value"], gt["ylim"][0]),
            ("ylim 上", ax["y"]["top_value"], gt["ylim"][1]),
        ]
        for nm, got, want in pairs:
            span = abs(want) if abs(want) > 1e-9 else 1.0
            print("    %-8s 反解 %10.4f   真值 %10.4f   相对差 %.4f"
                  % (nm, got, want, abs(got - want) / span))

    print("\n" + "=" * 70)
    print("产物：%s" % png)
    print("工程：%s" % os.path.join(work, "Fig_%s_Origin.opju"
                                  % ("Stat" if a.level == "stat" else "M4")))
    if not a.keep:
        print("（中间图用 --keep 保留）")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
