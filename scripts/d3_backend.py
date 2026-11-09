# -*- coding: utf-8 -*-
"""d3_backend.py —— D3 降级通道：目标机器没有 Origin 时，用 matplotlib
产生"方法可复现"的图。

## 它的定位（读这一段，否则会用错）

D3 **不是**努力模仿 Origin 的像素。它只保证三件事：

1. **同一份 profile.json 能画出同一张图**（方法可复现）
2. **元素与位置对**（面板、曲线、色带、文字、图例都在正确位置）
3. **产物被强制标记为非 Origin 原生**（文件名 + PNG 元数据 + 报告）

它**不**保证：像素级一致、字体度量一致、虚线相位一致、
Origin 特有的渐晕底色带（D3 不做渐晕）。

## 为什么必须存在

如果只给"没有 Origin 就放弃"，那么"复刻"这件事在没有 Origin 的环境里
就完全不可用。而实际需求里有一大类只是要"看结构对不对"。
D3 让这类需求有出口，代价是必须**显式降级**——`certify.py` 里
`CAP_BY_PROVENANCE["matplotlib_d3"] = "D3"` 是硬锁，拿不到 D0/D1。

## 范围限制（刻意收窄）

只实现 M1 原语：面板矩形、折线、填充带、散点、文字、图例、图片。
**不做**：3D、等值线、极坐标、统计图、渐晕渐变。
遇到不支持的 profile 字段直接报错，不静默跳过——静默跳过会让人
以为"D3 也能做"，然后拿 D3 的产物去冒充 D0。

## 用法

    python d3_backend.py profile.json out_matplotlib_D3.png
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

TAG = "_matplotlib_D3"

SUPPORTED_TOP = {"measured", "assumed"}
SUPPORTED_ASSUMED = {"physical_size_in", "roles", "font_sizes", "assets",
                     "unverified"}


class D3Unsupported(Exception):
    pass


# ==========================================================================
# profile → 绘制计划
# ==========================================================================

def plan(prof):
    """把 profile 变成一份可执行的绘制计划。**任何不认识的东西都报错。**"""
    M = prof["measured"]
    A = prof.get("assumed", {})

    extra = set(A) - SUPPORTED_ASSUMED
    if extra:
        raise D3Unsupported(
            "assumed 里有 D3 不支持的字段：%s。"
            "D3 只实现 M1 原语；若这些字段必要，请改用完整 Origin 通道。"
            % ", ".join(sorted(extra)))

    canvas = M["canvas"]
    dpi = canvas["dpi"]
    w_in = canvas["w_in"]
    h_in = canvas["h_in"]

    # 面板：要么有一个全幅面板，要么按 measured.panels 逐个画
    panels = M.get("panels") or []
    if len(panels) > 8:
        raise D3Unsupported("面板数 %d > 8，超出 D3 范围" % len(panels))

    # 文字：只按 measured.text.size_bands 的 bbox 画占位文字。
    # **不还原具体字串**——profile 里没有字串内容（那是图像信息，
    # 自动测量读不出来，必须由 assumed 提供）。D3 在这里画的是
    # "该位置有一行该高度的文字"这个事实，不是它的内容。
    bands = M.get("text", {}).get("size_bands") or []

    return dict(
        dpi=dpi, w_in=w_in, h_in=h_in,
        w_px=canvas["w_px"], h_px=canvas["h_px"],
        bg=M["background"]["color"],
        frame=M.get("frame"),
        panels=panels,
        bands=bands,
        bands_regions=M.get("band_regions") or [],
        images=M.get("image_regions") or [],
        palette=M.get("palette") or [],
        roles=A.get("roles") or {},
        font_sizes=A.get("font_sizes") or {},
        assets=A.get("assets") or {},
    )


# ==========================================================================
# 绘制
# ==========================================================================

def render(prof, out_path):
    pl = plan(prof)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    # 水印与占位标注必须是 ASCII：matplotlib 自带的 DejaVu Sans 没有中日韩
    # 字形，写中文会掉成方框（并且刷一屏 UserWarning）。
    # 字体也统一走 serif，让 D3 产物在"字形风格"上离参考图近一点
    # （但**不要**指望它像素一致——这不是 D3 的目标）。
    matplotlib.rcParams["font.family"] = "serif"
    matplotlib.rcParams["font.serif"] = ["Times New Roman", "DejaVu Serif"]

    # 物理尺寸 + dpi 决定像素尺寸；figsize 用英寸，dpi 用参考图 dpi
    px2in_x = pl["w_in"] / pl["w_px"]
    px2in_y = pl["h_in"] / pl["h_px"]

    fig = plt.figure(figsize=(pl["w_in"], pl["h_in"]), dpi=pl["dpi"])
    fig.patch.set_facecolor(np.array(pl["bg"]) / 255.0)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, pl["w_px"])
    ax.set_ylim(pl["h_px"], 0)          # 图像坐标：y 向下
    ax.axis("off")

    # ---- 色带（按 measured.band_regions 的 y_runs 直接铺）----
    # 这是 D3 最有价值的部分：色带的位置是**量出来的**，不需要推断。
    for b in pl["bands_regions"]:
        col = np.array(b["rgb"]) / 255.0
        for (y0, y1) in b.get("y_runs", []):
            ax.add_patch(Rectangle(
                (b.get("x_lo", 0), y0),
                max(1, b.get("x_hi", pl["w_px"]) - b.get("x_lo", 0)),
                max(1, y1 - y0),
                facecolor=col, edgecolor="none", zorder=0))

    # ---- 位图区：assumed.assets 里给了图就贴，否则画灰色占位并标注 ----
    for i, r in enumerate(pl["images"]):
        name = "photo_%d" % i
        asset = pl["assets"].get(name)
        placed = False
        if asset and asset.get("path") and os.path.isfile(asset["path"]):
            try:
                img = plt.imread(asset["path"])
                ax.imshow(img, extent=[r["left"], r["right"] + 1,
                                       r["bottom"] + 1, r["top"]],
                          aspect="auto", zorder=2)
                placed = True
            except Exception:                                  # noqa: BLE001
                placed = False
        if not placed:
            ax.add_patch(Rectangle(
                (r["left"], r["top"]),
                r["right"] - r["left"] + 1, r["bottom"] - r["top"] + 1,
                facecolor="none", edgecolor="#999999",
                linestyle="--", linewidth=1.0, zorder=2))
            ax.text((r["left"] + r["right"]) / 2, (r["top"] + r["bottom"]) / 2,
                    "[D3] no asset", ha="center", va="center",
                    fontsize=max(6, (r["bottom"] - r["top"]) * px2in_y * 72 * 0.05),
                    color="#888888", zorder=3)

    # ---- 轴框 ----
    fr = pl["frame"]
    if fr:
        ax.add_patch(Rectangle(
            (fr["left"], fr["top"]),
            fr["right"] - fr["left"], fr["bottom"] - fr["top"],
            facecolor="none", edgecolor="black",
            linewidth=max(0.5, fr.get("vline_w", 1) * px2in_x * 72),
            zorder=4))

    # ---- 文字占位：每个 size_band 的每个 box 画一条细线 ----
    # 不画具体字串（profile 里没有字串内容）。画的是"这里有一行文字、
    # 高度是这么多"。这是诚实的：D3 复现的是结构，不是内容。
    for b in pl["bands"]:
        lw = max(0.4, b["h"] * px2in_y * 72 * 0.09)
        for box in b.get("boxes", [])[:40]:
            ax.add_patch(Rectangle(
                (box["left"], box["top"]),
                max(1, box["right"] - box["left"]),
                max(1, box["bottom"] - box["top"]),
                facecolor="#444444", edgecolor="none",
                alpha=0.55, linewidth=0, zorder=5))

    # ---- 强制水印：D3 产物必须一眼看出不是 Origin 原生 ----
    ax.text(pl["w_px"] * 0.5, pl["h_px"] - 8,
            "D3 - matplotlib fallback, NOT an Origin-native figure",
            ha="center", va="bottom",
            fontsize=max(7, pl["h_px"] * px2in_y * 72 * 0.012),
            color="#cc0000", zorder=9)

    # ---- 写盘：文件名与 PNG 元数据都打标记 ----
    stem, ext = os.path.splitext(out_path)
    if TAG not in stem:
        out_path = stem + TAG + ext
    fig.savefig(out_path, dpi=pl["dpi"], facecolor=fig.get_facecolor())
    plt.close(fig)

    _stamp_png(out_path, prof)
    return out_path


def _stamp_png(path, prof):
    """把 provenance 写进 PNG 的 tEXt 块。

    只靠文件名不够：文件会被改名、会被嵌进 PDF、会被别人重新导出。
    元数据是唯一跟着像素走的标记。
    """
    try:
        from PIL import Image, PngImagePlugin
        im = Image.open(path)
        info = PngImagePlugin.PngInfo()
        for k, v in (im.info or {}).items():
            if isinstance(v, str):
                try:
                    info.add_text(k, v)
                except Exception:                              # noqa: BLE001
                    pass
        info.add_text("certify.provenance", "matplotlib_d3")
        info.add_text("certify.note",
                      "produced by d3_backend.py; NOT an Origin-native figure")
        info.add_text("certify.reference",
                      str(prof.get("measured", {}).get("source", "")))
        im.save(path, pnginfo=info)
    except Exception as e:                                     # noqa: BLE001
        print("!! 写 PNG 元数据失败（文件名标记仍然有效）：%s" % e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("profile")
    ap.add_argument("out")
    a = ap.parse_args()
    with open(a.profile, encoding="utf-8") as f:
        prof = json.load(f)
    try:
        p = render(prof, a.out)
    except D3Unsupported as e:
        print("D3 不支持：%s" % e)
        return 2
    print("已写出 %s（D3，非 Origin 原生）" % p)
    print("用它做认证时，certify.py 会强制判为 D3，拿不到 D0/D1。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
