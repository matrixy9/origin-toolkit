# -*- coding: utf-8 -*-
"""certify.py —— 给一次复刻裁定 D0–D3 等级，并**强制**执行降级规则。

## 为什么裁定要单独成一个程序

`qa_compare` 只管"像不像"，不管"算不算"。两者必须分开，因为后者是一份
**契约**：它规定了在什么条件下可以声称"复刻成功"。把契约写进代码而不是
写进文档，是因为文档会被跳过，代码不会。

历史上最容易发生的事：拿一张用 matplotlib 画的图，指标很好（MAD 1.x），
然后对外说"像素级复刻"。这在方法上是错的——它没有复刻 Origin 工程，
只是画了一张像的图。`certify` 的存在就是让这件事**技术上做不到**。

## 等级定义

| 级 | 判据 | 含义 |
|---|---|---|
| D0 | MAD ≤2 且尺寸精确 且 >40 ≤1.5% 且零 DIFF | 像素级 |
| D1 | MAD ≤10 且零 DIFF（位置/颜色在容差内） | 结构级 |
| D2 | 元素与位置对，但有 NEAR 项或有替代素材 | 版面级 |
| D3 | **非 Origin 原生**（matplotlib 降级通道） | 仅方法可复现 |

## 硬锁（不可绕过）

1. **D3 永远拿不到 D0/D1**，哪怕 MAD 是 0.0。
2. **来源必须结构可验**，不接受自述。判定依据：
   - 文件名或 PNG 元数据带 `_matplotlib_D3` → D3
   - 同目录同时存在 `.opju` 与 `.pdf`（Origin 产物）→ Origin 原生
   - 都不满足 → `unverified`，最高只给 D2
3. **有替代素材 → 最高 D2**。素材被替换（比如用参考图裁的图代替原始照片）
   必须在 `assumed.assets` 里声明，且等级要降。

## 用法

    python certify.py profile.json out.png [--json scorecard.json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import qa_compare as Q                                         # noqa: E402


# ==========================================================================
# 等级与上限
# ==========================================================================
LEVELS = ["D3", "D2", "D1", "D0"]

# 各来源的**最高**可得等级。D3 是硬锁：写在表里，不是写在 if 里，
# 这样加新来源时必须显式填这一格，不会忘。
CAP_BY_PROVENANCE = {
    "origin_native": "D0",
    "unverified":    "D2",   # 来源说不清 → 不给结构级
    "matplotlib_d3": "D3",   # 降级通道 → 永远只到 D3
}

PROV_FILE_TAG = "_matplotlib_D3"
PROV_META_KEY = "certify.provenance"


def lower(a, b):
    """取两者中较低（更差）的等级。"""
    return a if LEVELS.index(a) <= LEVELS.index(b) else b


# ==========================================================================
# 来源判定：**结构可验**，不看自述
# ==========================================================================

def png_text_metadata(path):
    """读 PNG 的 tEXt 块，返回 dict。读不到就返回空。"""
    try:
        from PIL import Image
        with Image.open(path) as im:
            return {k: v for k, v in (im.info or {}).items()
                    if isinstance(v, str)}
    except Exception:                                          # noqa: BLE001
        return {}


def detect_provenance(png_path, out_dir=None):
    """返回 (provenance, reason)。**只看证据，不看声明。**"""
    name = os.path.basename(png_path)
    meta = png_text_metadata(png_path)
    d = out_dir or os.path.dirname(os.path.abspath(png_path))

    # 1. 降级通道的标记（文件名 / 元数据）。这是唯一能拿到 D3 的入口，
    #    也必须是最先判的：否则先被 .opju 判成 origin_native 就漏锁了。
    if PROV_FILE_TAG in name:
        return "matplotlib_d3", "文件名含 %s" % PROV_FILE_TAG
    if meta.get(PROV_META_KEY) == "matplotlib_d3":
        return "matplotlib_d3", "PNG 元数据 %s=matplotlib_d3" % PROV_META_KEY

    # 2. Origin 原生：同目录有工程文件与矢量导出
    stem = os.path.splitext(name)[0]
    # 工程名不一定是 png 的 stem（案例里是 Fig_Q3_Origin.opju / ..._600dpi.png）
    opju = _find_ext(d, ".opju")
    pdf = _find_ext(d, ".pdf")
    if opju and pdf:
        return "origin_native", "同目录存在 %s 与 %s" % (
            os.path.basename(opju), os.path.basename(pdf))
    if opju:
        return "unverified", "只有 .opju 没有 .pdf（可能没做过矢量导出）"
    return "unverified", "同目录找不到 .opju；若确为 Origin 产物，请一并导出 .pdf"


def _find_ext(d, ext):
    if not os.path.isdir(d):
        return None
    for f in sorted(os.listdir(d)):
        if f.lower().endswith(ext):
            return os.path.join(d, f)
    return None


# ==========================================================================
# 替代素材检测
# ==========================================================================

def substituted_assets(prof):
    """返回被替换/裁自参考图的素材名列表。这类素材必须降级。"""
    out = []
    for name, v in (prof.get("assumed", {}).get("assets") or {}).items():
        if not isinstance(v, dict):
            continue
        if v.get("crop_from_ref") or v.get("substituted"):
            out.append(name)
    return out


# ==========================================================================
# 裁定
# ==========================================================================

def grade_from_metrics(res, prov):
    """先按指标定级，再按来源/素材封顶。"""
    m = res.get("metrics") or {}
    mad = m.get("mad")
    gt40 = m.get("frac_gt40")
    counts = res["counts"]
    ndiff = counts["DIFF"]
    ntotal = sum(counts.values())

    # ---- 指标级 ----
    if mad is None:
        base = "D2"
        why = "没有参考图，无法算全图指标"
    elif (mad <= Q.TH["mad_d0"] and gt40 <= Q.TH["gt40_d0"] and ndiff == 0):
        base = "D0"
        why = "MAD %.2f≤%.1f，>40 %.2f%%≤%.1f%%，无 DIFF" % (
            mad, Q.TH["mad_d0"], 100 * gt40, 100 * Q.TH["gt40_d0"])
    elif mad <= Q.TH["mad_d1"] and ndiff == 0:
        base = "D1"
        why = "MAD %.2f≤%.1f，无 DIFF" % (mad, Q.TH["mad_d1"])
    else:
        base = "D2"
        why = "MAD %.2f，DIFF %d/%d 项" % (mad, ndiff, ntotal)

    # ---- 封顶：来源 ----
    cap = CAP_BY_PROVENANCE.get(prov, "D2")
    final = lower(base, cap)
    notes = ["指标级 %s：%s" % (base, why)]
    if final != base:
        notes.append("因来源 %s 封顶到 %s" % (prov, cap))
    return final, notes


def certify(prof_path, png_path, out_dir=None):
    with open(prof_path, encoding="utf-8") as f:
        prof = json.load(f)
    ref = prof["measured"].get("source", "")
    if not (ref and os.path.isfile(ref)):
        # profile.json 里的 source 是**绝对路径**，案例目录一搬家就失效。
        # 这时退回到"产物同目录下的 REF*.png / ref*.png"——这是本项目的约定命名，
        # 先按约定找，找不到才认命（不给 MAD，等级自然降到 D2）。
        cand = []
        for d in (os.path.dirname(os.path.abspath(png_path)), os.getcwd()):
            if not os.path.isdir(d):
                continue
            for f in sorted(os.listdir(d)):
                low = f.lower()
                if low.endswith(".png") and (low.startswith("ref") or "ref_" in low):
                    cand.append(os.path.join(d, f))
        ref = cand[0] if cand else None
        if ref:
            print("  参考图：profile.source 失效，改用同目录 %s" % os.path.basename(ref))
    ref = ref if (ref and os.path.isfile(ref)) else None

    res = Q.compare(prof, png_path, ref)
    prov, prov_reason = detect_provenance(png_path, out_dir)

    grade, notes = grade_from_metrics(res, prov)

    # ---- 封顶：替代素材 ----
    subs = substituted_assets(prof)
    if subs:
        capped = lower(grade, "D2")
        if capped != grade:
            notes.append("存在替代素材 %s，最高只能 D2" % ", ".join(subs))
        grade = capped

    # ---- 未验证项：不降级，但必须随报告出现 ----
    unverified = prof.get("assumed", {}).get("unverified", [])

    return dict(
        figure=os.path.basename(os.path.dirname(os.path.abspath(prof_path))),
        profile=os.path.abspath(prof_path),
        artifact=os.path.abspath(png_path),
        reference=ref,
        provenance=prov,
        provenance_reason=prov_reason,
        grade=grade,
        notes=notes,
        metrics=res.get("metrics"),
        counts=res["counts"],
        rows=res["rows"],
        substituted_assets=subs,
        unverified=unverified,
        thresholds=Q.TH,
    )


# ==========================================================================
# 报告
# ==========================================================================

def render(c):
    L = []
    L.append("# 复刻认证\n")
    L.append("| 项 | 值 |")
    L.append("|---|---|")
    L.append("| 图件 | `%s`" % c["figure"])
    L.append("| 产物 | `%s`" % c["artifact"])
    L.append("| 参考 | `%s`" % (c["reference"] or "（无）"))
    L.append("| 来源 | **%s** —— %s" % (c["provenance"], c["provenance_reason"]))
    L.append("| **等级** | **%s** |" % c["grade"])
    m = c["metrics"] or {}
    if m:
        L.append("| MAD | %.2f / 255 |" % m["mad"])
        L.append("| >40 占比 | %.2f%% |" % (100 * m["frac_gt40"]))
    ct = c["counts"]
    L.append("| 核对项 | EXACT %d / PASS %d / NEAR %d / DIFF %d |"
             % (ct["EXACT"], ct["PASS"], ct["NEAR"], ct["DIFF"]))
    L.append("")
    L.append("## 裁定依据\n")
    for n in c["notes"]:
        L.append("- %s" % n)
    if c["substituted_assets"]:
        L.append("\n## 替代素材（已降级）\n")
        for s in c["substituted_assets"]:
            L.append("- `%s`" % s)
    if c["unverified"]:
        L.append("\n## 未验证项（必须随本报告一并交付）\n")
        for u in c["unverified"]:
            L.append("- [ ] %s" % u)
    L.append("\n## 逐项明细\n")
    L.append("| 核对项 | 参考 | 复刻 | 判定 | 备注 |")
    L.append("|---|---|---|---|---|")
    for r in c["rows"]:
        L.append("| %s | %s | %s | %s | %s |"
                 % (r["item"], r["ref"], r["out"], r["grade"], r["note"]))
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("profile")
    ap.add_argument("png")
    ap.add_argument("--out-dir", default="", help="产物所在目录（找 .opju 用）")
    ap.add_argument("--json", default="", help="把 scorecard 写成 JSON")
    ap.add_argument("--md", default="", help="把报告写成 Markdown")
    a = ap.parse_args()

    c = certify(a.profile, a.png, a.out_dir or None)
    print(render(c))

    ok = c["grade"] in ("D0", "D1")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(c, f, indent=1, ensure_ascii=False)
        print("scorecard -> %s" % a.json)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(render(c))
        print("报告 -> %s" % a.md)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
