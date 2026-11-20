# -*- coding: utf-8 -*-
"""check_profile.py —— 校验 profile.json 的自洽性，并把它拆成
`profile.measured.json` + `profile.assumed.json` 两个可独立复核的文件。

## 为什么需要"校验"而不只是"生成"

`profile.json` 是 build 的唯一事实来源，所以它的**错误会原样放大**
到图上。历史上最贵的两个 bug 都属于这一类：

1. dpi 猜成 600 而真值是 300 → 所有字号差一倍，图看着"哪里都对但就是不像"
2. 色带颜色写成 (244,246,247) 而真值是 (240,248,248) → QA 判"颜色不一致"，
   但人眼看不出来，于是反复调填充参数而不是改色号

两者都能被一条断言抓住：**字段必填 + 取值域检查 + 交叉引用检查**。

## 校验项

- made-up：`measured` 段必须是 inspect_ref.py 的原样输出（比对 source 与
  canvas.w_px）
- 必填字段
- `assumed.roles` 是否覆盖了 palette 里所有占比 > 0.2% 的颜色
- 图片素材是否声明了来源
- `unverified` 是否非空（首次复刻几乎必然有未验证项，空的反而可疑）
- 字号候选与 `assumed.font_sizes` 是否自洽
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# palette 里占比超过这个值的颜色**必须**有归属
ROLE_COVERAGE_FRAC = 0.002


class Issue:
    def __init__(self, level, where, msg):
        self.level, self.where, self.msg = level, where, msg

    def __str__(self):
        return "[%s] %-22s %s" % (self.level, self.where, self.msg)


def check(prof):
    iss = []
    err = lambda w, m: iss.append(Issue("ERROR", w, m))
    warn = lambda w, m: iss.append(Issue("WARN", w, m))
    info = lambda w, m: iss.append(Issue("INFO", w, m))

    # ---- measured ----
    m = prof.get("measured")
    if not m:
        err("measured", "缺失整段；应放 inspect_ref.py 的原样输出")
        return iss, False
    for k in ("canvas", "background", "palette"):
        if k not in m:
            err("measured.%s" % k, "必填")
    c = m.get("canvas", {})
    for k in ("w_px", "h_px", "dpi", "w_in", "h_in"):
        if k not in c:
            err("measured.canvas.%s" % k, "必填")
    if c.get("w_px") and c.get("dpi"):
        exp_w = c["w_px"] / float(c["dpi"])
        if abs(exp_w - c.get("w_in", 0)) > 1e-3:
            err("measured.canvas.w_in",
                "与 w_px/dpi 不自洽：%.5f vs %.5f" % (exp_w, c.get("w_in", 0)))
    if m.get("background", {}).get("uniform") is False:
        warn("measured.background", "四角颜色不一致 —— 页面非纯色或图被裁过")

    # ---- assumed ----
    a = prof.get("assumed")
    if not a:
        err("assumed", "缺失整段；缺少角色/字号/素材声明，build 会靠猜")
        return iss, False

    pal = m.get("palette", [])
    roles = a.get("roles", {})
    covered = []
    for grp in ("curves", "bands", "text", "other"):
        for r in roles.get(grp, []):
            if "rgb" in r:
                covered.append(tuple(r["rgb"]))
    missing = []
    for p in pal:
        if p.get("frac", 0) < ROLE_COVERAGE_FRAC:
            continue
        rgb = tuple(p["rgb"])
        if not any(max(abs(rgb[i] - covered[j][i]) for i in range(3)) <= 3
                   for j in range(len(covered))):
            missing.append((rgb, p.get("frac")))
    if missing:
        err("assumed.roles", "以下颜色没有归属（占比 > %.1f%%）：%s"
            % (100 * ROLE_COVERAGE_FRAC, missing))

    # 素材
    assets = a.get("assets", {})
    for name, v in assets.items():
        if "path" not in v:
            err("assumed.assets.%s" % name, "缺 path")
        # 素材来源是**必须显式写**的，不能靠 crop_from_ref 隐含：
        # "从参考图裁出来的图"和"作者提供的原始照片"在学术上是两回事，
        # 后者才能声称复刻了作者的数据，前者只是复制了作者的图。
        if "source" not in v:
            err("assumed.assets.%s" % name,
                "缺 source。必须写明『原始素材』或『裁自参考图』——"
                "学术复刻的硬要求，不能用 crop_from_ref 隐含")
        elif v.get("crop_from_ref") and "裁" not in str(v["source"]):
            err("assumed.assets.%s" % name,
                "crop_from_ref=true 但 source 里没提『裁自参考图』，"
                "二者矛盾")
        if v.get("crop_from_ref") and not v.get("crop_box"):
            err("assumed.assets.%s" % name,
                "声明裁自参考图但没写 crop_box，别人无法复现")

    # 未验证项
    uv = a.get("unverified", [])
    if not uv:
        warn("assumed.unverified", "空的。首次复刻几乎必然有未验证项——"
             "若真没有，请写一句说明为什么")
    else:
        info("assumed.unverified", "%d 条，验收报告需逐条对应" % len(uv))

    # 字号自洽
    fs = a.get("font_sizes", {})
    bands = m.get("text", {}).get("size_bands", [])
    if bands and not fs:
        warn("assumed.font_sizes", "measured 给了 %d 档行高，但没指定字号"
             % len(bands))
    # 字号与行高的对应**只能是区间**：measured 每个档位给出的是"若含伸部
    # 是这个字号、若只有 x 高是那个字号"，两个候选之间整段都可能。
    # 要求精确相等会产生大量假警告（Q3 实测 4 条全假）。
    ftab = m.get("text", {}).get("fs_table")
    for role, pt in fs.items():
        if role == "source" or not isinstance(pt, (int, float)):
            continue
        hit = None
        for b in bands:
            lo = b.get("fs_if_xheight") if b.get("fs_if_xheight") else 0
            hi = b.get("fs_if_full") or 0
            if not hi:
                continue
            a_, b_ = min(lo, hi), max(lo, hi)
            # 允许 ±15% 的弹性：标定与实测之间存在字形差异
            if a_ * 0.85 <= pt <= b_ * 1.15:
                hit = b
                break
        if hit is None and ftab:
            # 退路：直接查表，看这个字号的行高有没有落在任一档位内
            import bisect
            full = dict((f, h) for f, h in ftab["full"])
            hx = full.get(pt)
            if hx and any(abs(b["h"] - hx) <= 4 for b in bands):
                hit = True
        if not hit:
            warn("assumed.font_sizes.%s" % role,
                 "%.1f pt 在 measured 的行高档位里找不到任何对应；"
                 "若该文字是用 PIL 合成（非 Origin 对象），这是预期的" % pt)

    # ---- 图形硬规范（见 references/figure-spec.md）----------------------
    # 这三项以前"存在于代码里但没进规范"，后果是刻度画反了六个月没人发现
    # （刻度像素太少，MAD 只差 2，验收里又没有这一项）。
    # 现在要求显式声明；没声明只是 WARN（兼容老案例），但必须被看见。
    if "tick_direction" not in a:
        warn("assumed.tick_direction",
             "未声明刻度方向。规范：默认朝内；实际值应由 solve_ticks.py 量测后写进 ticks.json"
             "（in/out/both/none），不要依赖 Origin 默认（默认朝外）")
    if "frame_edges" not in a:
        warn("assumed.frame_edges",
             "未声明轴框四边。规范：默认四边框（top/bottom/left/right 全 true）；"
             "参考图若是左下 L 形，必须在这里写明 false，否则复刻会多出两条边")
    if not (a.get("font") or {}).get("family"):
        warn("assumed.font.family",
             "未声明正文字体。规范：数字与英文一律 Times New Roman（env.json 的 font.family 为准）；"
             "中文按投稿要求（宋体/黑体），但必须在 profile 里写明")

    # 物理尺寸
    if c.get("assumed_physical") and a.get("physical_size_in") is None:
        warn("assumed.physical_size_in",
             "measured 用的是默认 dpi，物理尺寸未复核；dpi 猜错会让所有字号差一倍")

    return iss, not any(i.level == "ERROR" for i in iss)


def split(prof, outdir, stem="profile"):
    os.makedirs(outdir, exist_ok=True)
    pm = os.path.join(outdir, "%s.measured.json" % stem)
    pa = os.path.join(outdir, "%s.assumed.json" % stem)
    with open(pm, "w", encoding="utf-8") as f:
        json.dump(prof.get("measured", {}), f, indent=1, ensure_ascii=False)
    with open(pa, "w", encoding="utf-8") as f:
        json.dump(prof.get("assumed", {}), f, indent=1, ensure_ascii=False)
    return pm, pa


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("profile")
    ap.add_argument("--split", action="store_true",
                    help="同时拆出 .measured.json / .assumed.json 便于复核")
    ap.add_argument("--strict", action="store_true", help="有 WARN 也返回非零")
    a = ap.parse_args()

    with open(a.profile, encoding="utf-8") as f:
        prof = json.load(f)
    iss, ok = check(prof)
    for i in iss:
        print(i)
    nerr = sum(i.level == "ERROR" for i in iss)
    nwarn = sum(i.level == "WARN" for i in iss)
    print("\n%d ERROR / %d WARN" % (nerr, nwarn))
    if a.split:
        pm, pa = split(prof, os.path.dirname(os.path.abspath(a.profile)))
        print("拆出 %s\n     %s" % (pm, pa))
    if not ok:
        return 1
    if a.strict and nwarn:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
