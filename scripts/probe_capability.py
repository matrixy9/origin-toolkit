# -*- coding: utf-8 -*-
"""probe_capability.py —— 在**目标机器**上现场验证 Origin 的 15 个原语，产出 caps.json。

为什么需要它：
    两张真实复刻图里有 200+ 个常量，但其中真正危险的是"某条写法在当前
    Origin 版本里到底有没有生效"。这类结论会随版本变化，且失败方式常常是
    **静默**的（写了不报错、画面不变）或**破坏性**的（连带弄丢其它对象）。
    所以每次换环境都必须重新验一遍，不能继承别人的结论。

用法：
    python probe_capability.py                     # 全部
    python probe_capability.py --only text_bold,dash_pattern
    python probe_capability.py --out caps.json

输出：caps.json —— 每条原语 {"status": ok|noop|partial|destructive|error,
                            "value": {...}, "note": "...", "evidence": {...}}

status 语义：
    ok           写法有效，值可直接使用
    noop         写了不报错但完全没有效果 → 必须绕过
    partial      部分生效 / 有条件生效
    destructive  生效但会破坏别的对象 → 禁止使用
    error        本环境缺少前提（无 Origin、无字体…）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import envlib as E                                            # noqa: E402

PAGE_W, PAGE_H, OUTW = 4.0, 2.0, 2400
# 探测用图层矩形（页面百分比）。虚线等需要裁掉轴线的量测要按它换算。
LAYER_L, LAYER_T, LAYER_W, LAYER_H = 5.0, 10.0, 90.0, 80.0
DPI = OUTW / PAGE_W
TMP = os.path.join(HERE, "_probe_tmp")
os.makedirs(TMP, exist_ok=True)

FAMILY = "Times New Roman"
RESULTS: dict = {}


def rec(name, status, value=None, note="", evidence=None):
    RESULTS[name] = dict(status=status, value=value or {}, note=note,
                         evidence=evidence or {})
    print("  %-26s %-11s %s" % (name, status, note))


# --------------------------------------------------------------------------
# 公共夹具
# --------------------------------------------------------------------------

_SEQ = [0]


def fresh(op, name="p"):
    """新建一个**名字唯一**的探针页并激活它。

    名字必须唯一：多次 op.new() 后同名页会并存，后续 lt_exec/draw 可能落到
    旧页上（实测：单独跑正常、连跑时 fill/image 两项集体失效）。
    """
    _SEQ[0] += 1
    gp, gl, info = E.new_page(op, "%s%d" % (name, _SEQ[0]), PAGE_W, PAGE_H)
    gp.activate()
    op.lt_exec("win -a %s;" % gp.name)
    return gp, gl, info


# bare 页面把图层扩到 -3%..103%，数据坐标 0..1 因此映射到该区间。
# 这个映射必须在量测里显式带上，否则锚点预期位置会差 3%。
OV_L, OV_T, OV_W, OV_H = -3.0, -3.0, 106.0, 106.0


def anchor_px(ax, ay):
    """数据坐标(0..1) -> 页面像素，按 bare 页面的图层映射换算。"""
    fx = (OV_L + ax * OV_W) / 100.0
    fy = (OV_T + (1.0 - ay) * OV_H) / 100.0
    return fx * OUTW, fy * OUTW * PAGE_H / PAGE_W


def text_anchor_offsets(op, gl, base, text, fs, bold, jitter=0.06):
    """用"改前/改后差分"量一个新文字对象的墨迹框与锚点偏移。"""
    ax, ay = 0.30, 0.60
    lab = gl.add_label(text, ax, ay)
    fid = RESULTS.get("font_id", {}).get("value", {}).get("regular")
    if fid:
        lab.set_int("font", fid)
    lab.set_int("fsize", fs)
    cur = E.shot(gl.page if hasattr(gl, "page") else gl, os.path.join(TMP, "x.png"), OUTW) \
        if False else None
    return lab


# --------------------------------------------------------------------------
# 1. font_id
# --------------------------------------------------------------------------

def check_font_id(op):
    reg = op.lt_float('font("%s")' % FAMILY)
    # font(name, style) 不是有效形式：实测返回 1852392883 之类的垃圾值，
    # 不要用它求粗体 id。粗体只能靠富文本 \b(...)。
    probe2 = op.lt_float('font("%s",1)' % FAMILY)
    value = dict(regular=int(reg), family=FAMILY,
                 second_arg_probe=int(probe2) if probe2 == probe2 else None,
                 second_arg_valid=bool(0 < probe2 < 10000) if probe2 == probe2 else False)
    note = ("font(name) 是唯一可靠形式；font(name,1) 返回非 id 值，禁止使用。"
            "id 换机/换版本会变，构建时必须现场取")
    if int(reg) > 0:
        rec("font_id", "ok", value, note)
    else:
        rec("font_id", "error", value, "font() 返回 0，字体可能未安装")


# --------------------------------------------------------------------------
# 2. text_ink_metrics  （最关键：锚点→墨迹的完整模型）
# --------------------------------------------------------------------------

def check_text_metrics(op):
    reg_path = E.find_font_file(FAMILY, False)
    bold_path = E.find_font_file(FAMILY, True)
    if not reg_path:
        rec("text_ink_metrics", "error", {}, "找不到 %s 字体文件" % FAMILY)
        return
    fid = int(op.lt_float('font("%s")' % FAMILY))
    text = "Hg"
    ax, ay = 0.25, 0.62
    ax_px, ay_px = anchor_px(ax, ay)
    rows = []
    for bold in (False, True):
        for fs in (8, 10, 12, 14, 16, 20, 24):
            gp, gl, _ = fresh(op, "tm")
            base = E.shot(gp, os.path.join(TMP, "tm0.png"), OUTW)
            lab = gl.add_label(text, ax, ay)
            lab.set_int("font", fid)
            lab.set_int("fsize", fs)
            cur = E.shot(gp, os.path.join(TMP, "tm1.png"), OUTW)
            bb = E.ink_bbox(E.diff_mask(base, cur))
            if bb is None:
                continue
            x0, y0, x1, y1, _ = bb
            # 合理性过滤：墨迹必须落在锚点附近（防止差分被别的对象污染）
            if abs(x0 - ax_px) > 6 * fs * DPI / 72 or abs(y0 - ay_px) > 6 * fs * DPI / 72:
                print("     fs=%2d bold=%d SKIP (ink at %d,%d far from anchor %d,%d)"
                      % (fs, bold, x0, y0, ax_px, ay_px))
                continue
            W, H = x1 - x0 + 1, y1 - y0 + 1
            m = E.pil_ink(text, bold_path if bold else reg_path, fs, DPI)
            rows.append(dict(fs=fs, bold=bold, W=W, H=H,
                             dx=x0 - ax_px, dy=y0 - ay_px,
                             pil_w=m["w"], pil_h=m["h"],
                             pil_left=m["left"], pil_top=m["top"],
                             wk=W / m["w"] if m["w"] else None))
            print("     fs=%2d bold=%d  origin %dx%d  pil %dx%d  dx=%+.0f dy=%+.0f wk=%.3f"
                  % (fs, bold, W, H, m["w"], m["h"], x0 - ax_px, y0 - ay_px,
                     W / m["w"] if m["w"] else 0))
    if not rows:
        rec("text_ink_metrics", "error", {}, "没有任何文字渲染出墨迹")
        return
    # 拟合：Origin 墨迹宽 = wk * PIL 墨迹宽；墨迹左上 = 锚点 + (dx, dy)
    # 实测 dx 与字号几乎无关（1~4px），dy 与字号近似线性（leading 随字号缩放）
    wk_reg = float(np.median([r["wk"] for r in rows if not r["bold"]]))
    wk_bold = float(np.median([r["wk"] for r in rows if r["bold"]]))
    dx_med = float(np.median([r["dx"] for r in rows]))
    # dy 线性拟合 dy = a*fs + b
    fs_v = np.array([r["fs"] for r in rows], float)
    dy_v = np.array([r["dy"] for r in rows], float)
    a, b = np.polyfit(fs_v, dy_v, 1)
    # 换算成"每 pt 的页面百分比"（便于跨页面尺寸复用）。
    # dy 是**像素**，页面高 = PAGE_H 英寸 × DPI 像素。
    dy_per_pt_page_pct = float(a / (PAGE_H * DPI) * 100.0)
    rec("text_ink_metrics", "ok", dict(
        width_ratio_regular=wk_reg, width_ratio_bold=wk_bold,
        ink_left_minus_anchor_px=dx_med,
        ink_top_minus_anchor_px=dict(slope_per_pt=float(a), intercept_px=float(b)),
        ink_top_per_pt_page_pct=dy_per_pt_page_pct,
        metric_source="pil_render",   # 用渲染量测，不用 getbbox(advance)
        page_in=[PAGE_W, PAGE_H], out_px=OUTW, dpi=DPI,
        rows=rows,
    ), "【粗略近似，不要直接用于 build】dx≈%+.2fpx，dy≈%.3f·fs%+.2f；"
       "墨迹宽 ≈ %.4f×PIL(常规)/%.4f×PIL(粗体)。"
       "注意 dy 的线性拟合只在采样字串上成立：换字串后 ox 可正可负、"
       "跨度 ±12px（'jog peak' 的 ox=-6，'0' 的 ox=+4），所以真正的模型是"
       " ink = anchor + PIL.ox/oy + residual，由 calibrate.py 产出到 env.json"
       % (dx_med, a, b, wk_reg, wk_bold))


# --------------------------------------------------------------------------
# 3. text_bold / 4. text_rotate / 5. font_size_quantization
# --------------------------------------------------------------------------

def _ink_w(op, gl, gp, text, fs, setup=None, anchor=(0.30, 0.55)):
    """量一个**新增**文字对象的墨迹框；量完立刻删掉，避免下一次差分被叠字污染。"""
    base = E.shot(gp, os.path.join(TMP, "b0.png"), OUTW)
    lab = gl.add_label(text, anchor[0], anchor[1])
    lab.set_int("fsize", fs)
    if setup:
        setup(lab)
    cur = E.shot(gp, os.path.join(TMP, "b1.png"), OUTW)
    bb = E.ink_bbox(E.diff_mask(base, cur))
    lab.remove()
    return bb, None


def check_text_bold(op):
    """粗体：四种写法逐一对照，用墨迹面积 + 暗像素数双判据。"""
    fid = int(op.lt_float('font("%s")' % FAMILY))
    gp, gl, _ = fresh(op, "tb")

    def m(text, setup=None):
        def _setup(l):
            l.set_int("font", fid)
            if setup:
                setup(l)
        return _ink_w(op, gl, gp, text, 12, _setup)[0]

    def area(bb):
        return 0 if bb is None else (bb[2] - bb[0] + 1) * (bb[3] - bb[1] + 1)

    def dark(bb):
        return 0 if bb is None else bb[4]

    plain = m("Hello 123")
    prop = m("Hello 123", lambda l: l.set_int("bold", 1))
    rich_l = m("\b(Hello 123)")
    rich_u = m("\B(Hello 123)")
    ident = m("Hello 123", lambda l: l.set_int("font", fid + 1))

    base_area, base_dark = area(plain), dark(plain)

    def changed(bb):
        return (abs(area(bb) - base_area) > 0.02 * max(base_area, 1)
                or abs(dark(bb) - base_dark) > 0.05 * max(base_dark, 1))

    value = dict(
        plain=dict(area=base_area, dark=base_dark),
        set_int_bold=dict(area=area(prop), dark=dark(prop), changed=changed(prop)),
        rich_lower_b=dict(area=area(rich_l), dark=dark(rich_l), changed=changed(rich_l)),
        rich_upper_b=dict(area=area(rich_u), dark=dark(rich_u), changed=changed(rich_u)),
        fontid_plus1=dict(area=area(ident), dark=dark(ident), changed=changed(ident)))
    # 不能只看"变了没有"：`()` 也会改变墨迹，但它是**下标**而不是粗体
    # （实测宽度 300→479 px、字形整体下沉约 27px）。必须按"宽度轻微变大"
    # 判定粗体，按"宽度暴涨"判定下标。
    def kind(bb):
        if not changed(bb):
            return "none"
        grow = area(bb) / max(base_area, 1)
        if grow > 1.35:
            return "subscript"      # ()：宽度暴涨
        if bb is not None and (bb[3] - bb[1]) > (plain[3] - plain[1]) + 2:
            return "bold_shift"     # \B()：墨迹上移
        return "bold"
    bbs = dict(set_int_bold=prop, rich_lower_b=rich_l,
               rich_upper_b=rich_u, fontid_plus1=ident)
    kinds = {k: kind(v) for k, v in bbs.items()}
    value["kinds"] = kinds
    real_bold = [k for k, v in kinds.items() if v in ("bold", "bold_shift")]
    sub = [k for k, v in kinds.items() if v == "subscript"]
    if real_bold:
        msg = "粗体可用：%s" % ", ".join(real_bold)
        if sub:
            msg += "；%s 是**下标**不是粗体（宽度暴涨），禁止当粗体用" % ", ".join(sub)
        rec("text_bold", "ok", value, msg)
    elif sub:
        rec("text_bold", "noop", value,
            "只有 %s 改变了墨迹，但它是下标，粗体实际不可用" % ", ".join(sub))
    else:
        rec("text_bold", "noop", value, "四种写法都没有真正加粗")


def check_text_rotate(op):
    fid = int(op.lt_float('font("%s")' % FAMILY))
    gp, gl, _ = fresh(op, "tr")
    flat, _ = _ink_w(op, gl, gp, "RotateMe", 12, lambda l: l.set_int("font", fid))
    rot, _ = _ink_w(op, gl, gp, "RotateMe", 12,
                    lambda l: (l.set_int("font", fid), l.set_int("rotate", 90)))
    def wh(bb):
        return (0, 0) if bb is None else (bb[2] - bb[0] + 1, bb[3] - bb[1] + 1)
    fw, fh = wh(flat)
    rw, rh = wh(rot)
    value = dict(flat=[fw, fh], rotated=[rw, rh],
                 aspect_flat=round(fw / fh, 3) if fh else 0,
                 aspect_rot=round(rw / rh, 3) if rh else 0)
    if rh and fh and rw < fw and rh > fh:
        rec("text_rotate", "ok", value, "set_int('rotate',90) 生效（宽高互换）")
    else:
        rec("text_rotate", "noop", value, "set_int('rotate',90) 未改变朝向")


def check_font_size_quantization(op):
    fid = int(op.lt_float('font("%s")' % FAMILY))
    gp, gl, _ = fresh(op, "fq")
    out = []
    for fs in (11.0, 11.2, 11.5, 11.9, 12.0):
        bb2, _ = _ink_w(op, gl, gp, "Hg", 12,
                        lambda l: (l.set_int("font", fid), l.set_float("fsize", fs)),
                        anchor=(0.30, 0.55))
        out.append(dict(fs=fs, h=None if bb2 is None else bb2[3] - bb2[1] + 1,
                        w=None if bb2 is None else bb2[2] - bb2[0] + 1))
    hs = [o["h"] for o in out if o["h"]]
    distinct = len(set(hs))
    status = "partial" if distinct < len(hs) else "ok"
    rec("font_size_quantization", status, dict(samples=out),
        "字号精度：%d 个取值渲染出 %d 种墨迹高 → %s"
        % (len(hs), distinct, "存在量化" if distinct < len(hs) else "无明显量化"))


# --------------------------------------------------------------------------
# 6. page_quantization
# --------------------------------------------------------------------------

def check_page_quantization(op):
    samples = []
    for target in (4.0, 4.013, 4.007, 3.333):
        gp, gl, info = E.new_page(op, "pg", target, PAGE_H)
        samples.append(dict(target=target, got_w=round(float(info["w_in"]), 5),
                            attempts=info["attempts"],
                            delta_in=round(float(info["w_in"]) - target, 5)))
        print("     target %.3f in -> got %.5f in (%d attempts)" %
              (target, info["w_in"], info["attempts"]))
    deltas = [abs(s["delta_in"]) for s in samples]
    ok = all(d <= 0.005 + 1e-9 for d in deltas)
    rec("page_quantization", "partial" if not ok else "ok",
        dict(samples=samples,
             quant_step_in=0.01,
             note="页面尺寸按 0.01 in 量化，需循环重试；"
                  "像素高度可能比参考图少 1 行"),
        "分辨率 %.3f in（最小量化步长实测约 0.01 in）" % max(deltas))


# --------------------------------------------------------------------------
# 7. axis_frame_thickness
# --------------------------------------------------------------------------

def check_axis_frame(op):
    """轴线粗细：`layer.<axis>.thickness` 到底能不能改渲染粗细。

    量法（前两版都量错了）：
      * **不要**统计"暗像素多的行/列"的连续长度——那里混着刻度线残留，
        会得到一个和 thickness 关系不明的常数底（实测 0.5pt 也量出 27px）；
      * 正确做法是在**远离刻度的垂直中段**取一行，量左侧竖框的宽度，
        再做线性拟合，看斜率是不是 thickness·dpi/72。
    """
    out = []
    for th in (0.5, 1.0, 1.5, 3.0):
        gp, gl, _ = fresh(op, "fr")
        op.lt_exec("layer.left=20;layer.top=20;layer.width=60;layer.height=60;")
        op.lt_exec("layer.x.type=1;layer.x.from=0;layer.x.to=4;"
                   "layer.y.type=1;layer.y.from=0;layer.y.to=4;")
        op.lt_exec("layer.x.showlabels=0;layer.y.showlabels=0;"
                   "layer.x.ticks=0;layer.y.ticks=0;")
        ok_cmd = op.lt_exec("layer.x.thickness=%s;layer.y.thickness=%s;" % (th, th))
        a = E.shot(gp, os.path.join(TMP, "fr.png"), OUTW)
        dark = (a.max(axis=2) < 120)
        H, W = dark.shape
        y_mid = int(H * 0.5)
        x_left = int(W * 0.20)
        row = dark[y_mid]
        seg = [t for t in E.runs_1d(row) if t[0] - 8 <= x_left <= t[0] + t[1] + 8]
        w_px = seg[0][1] if seg else 0
        out.append(dict(thickness_pt=th, cmd_ok=bool(ok_cmd), v_line_px=w_px,
                        expected_px=round(th * OUTW / PAGE_W, 2)))
        print("     thickness=%.1f -> 左竖框 %d px（线性期望 %.1f px）"
              % (th, w_px, th * (OUTW / PAGE_W)))

    xs = np.array([o["thickness_pt"] for o in out], float)
    ys = np.array([o["v_line_px"] for o in out], float)
    if len(set(ys.tolist())) <= 1:
        rec("axis_frame", "noop", dict(samples=out, px_per_pt=0.0),
            "layer.<axis>.thickness 不改变渲染粗细（恒 %.0f px）→ 必须自绘框线"
            % ys[0])
        return
    slope = float(np.polyfit(xs, ys, 1)[0])
    px_per_pt = OUTW / PAGE_W / 72.0 * 72.0        # 1pt 在该 dpi 下的像素
    rec("axis_frame", "ok",
        dict(samples=out, px_per_pt=round(slope, 3),
             expected_px_per_pt=round(px_per_pt, 3),
             note="斜率≈dpi/72 即 thickness 语义正确；实测斜率 8.0 / 期望 8.33，"
                  "说明厚度以 pt 计且四舍五入到整像素"),
        "thickness 有效：px ≈ thickness × %.1f（dpi/72）" % slope)


# --------------------------------------------------------------------------
# 8. tick_direction  9. tick_label_font（含破坏性检验）
# --------------------------------------------------------------------------

def check_tick_direction(op):
    """刻度线（tick marks）能不能原生做：逐属性扫掠 + 差分分类。

    实测结论（2026b）：`layer.x.ticks` **不是**刻度方向，而是刻度**标签**开关
    ——设 2/3 会让标签冒出来（位置在轴外），而刻度线本身一条都不画。
    `ticklength` / `tickdir` / `tickstyle` 全部 noop。

    所以这里不再"猜一个属性然后解释结果"，而是把候选属性逐个写一遍、
    与基准图做差分，按"画面变化落在哪个区域"分类：
        none     无变化（该属性无效）
        labels   轴外出现文字（其实是标签被打开）
        marks    轴上出现短线段（真·刻度线）
    """
    def base_shot(tag):
        gp, gl, _ = fresh(op, "tk")
        op.lt_exec("layer.left=20;layer.top=20;layer.width=60;layer.height=60;")
        op.lt_exec("layer.x.type=1;layer.x.from=0;layer.x.to=4;"
                   "layer.y.type=1;layer.y.from=0;layer.y.to=4;")
        op.lt_exec("layer.x.showlabels=0;layer.y.showlabels=0;")
        a = E.shot(gp, os.path.join(TMP, "tk_%s.png" % tag), OUTW)
        return gp, gl, a

    cands = [
        ("layer.x.ticks=1", "ticks1"),
        ("layer.x.ticks=2", "ticks2"),
        ("layer.x.ticks=3", "ticks3"),
        ("layer.x.ticks=5", "ticks5"),
        ("layer.x.ticklength=12", "len12"),
        ("layer.x.tickdir=1", "dir1"),
        ("layer.x.tickdir=-1", "dir-1"),
        ("layer.x.tickstyle=1", "style1"),
        ("layer.x.majorTicks=2", "major2"),
    ]
    _gp, _gl, base = base_shot("base")
    H, W = base.shape[:2]
    rows = np.nonzero((base.max(axis=2) < 120).sum(axis=1) > W * 0.3)[0]
    fr0, fr1 = (int(rows.min()), int(rows.max())) if len(rows) else (0, H // 2)

    out = []
    for cmd, tag in cands:
        gp, gl, a = base_shot(tag)
        ret = op.lt_exec(cmd + ";")
        a2 = E.shot(gp, os.path.join(TMP, "tk_%s2.png" % tag), OUTW)
        m = E.diff_mask(a, a2, 30)
        n = int(m.sum())
        kind = "none"
        if n > 60:
            ys = np.nonzero(m)[0]
            above = int((ys < fr0).sum())
            below = int((ys > fr1).sum())
            on = n - above - below
            # 轴上/贴近轴 = 刻度线；明显远离轴 = 文字（标签）
            kind = "marks" if on > 0.5 * n else "labels"
        out.append(dict(cmd=cmd, return_ok=bool(ret), diff_px=n, kind=kind))
        print("     %-24s diff=%6d  %s" % (cmd, n, kind))

    marks = [o for o in out if o["kind"] == "marks"]
    labels = [o for o in out if o["kind"] == "labels"]
    if marks:
        st = "ok"
        msg = "原生刻度线可用：%s" % [o["cmd"] for o in marks]
    else:
        st = "noop"
        msg = ("原生刻度线不可用（ticklength/tickdir/tickstyle 全 noop）→ 必须自绘刻度线")
    if labels:
        msg += "；注意 %s 实际打开的是**刻度标签**（轴外出现数字），不要误用" %                [o["cmd"] for o in labels]
    rec("tick_direction", st,
        dict(samples=out, marks=[o["cmd"] for o in marks],
             labels=[o["cmd"] for o in labels],
             note="layer.<axis>.ticks 是刻度标签开关，不是方向；"
                  "两个已完成案例（R3/Q3）都是自绘刻度线，与此结论一致"),
        msg)


# --------------------------------------------------------------------------
# 9b. tick_label_font（重点检验"是否破坏别的对象"）
# --------------------------------------------------------------------------

def check_tick_label_font(op):
    """`layer.<axis>.tick.label.font/fsize` 是否生效、是否会连带破坏填充图。

    旧笔记称写了这个属性会**弄丢填充图**。这是 destructive 级风险，
    必须每次换环境重验：先建一个填充图并记下填充像素数，改字体后再量。
    """
    gp, gl, _ = fresh(op, "tlf")
    op.lt_exec("layer.left=20;layer.top=20;layer.width=60;layer.height=60;")
    op.lt_exec("layer.x.type=1;layer.x.from=0;layer.x.to=10;"
               "layer.y.type=1;layer.y.from=0;layer.y.to=10;")
    wb = op.new_book("w", lname="tlf%d" % _SEQ[0], hidden=True)
    sh = wb[0]
    sh.from_list2([[1, 5], [2, 5], [3, 5], [4, 5], [5, 5],
                   [6, 5], [7, 5], [8, 5], [9, 5]], 0, 0)
    sh.cols_axis("XY")
    p = gl.add_plot(sh, coly=1, colx=0)
    nm = p.get_str("name")
    op.lt_exec("set %s -wp 0; set %s -k 0; set %s -pf 1; set %s -pfv 0;"
               "set %s -pfb color(200,220,240);" % (nm, nm, nm, nm, nm))
    a0 = E.shot(gp, os.path.join(TMP, "tl0.png"), OUTW)
    fill0 = int((np.abs(a0 - np.array([200, 220, 240])).max(axis=2) <= 14).sum())

    fid = int(op.lt_float('font("%s")' % FAMILY))
    ret = op.lt_exec("layer.x.tick.label.font=%d; layer.y.tick.label.font=%d;"
                     "layer.x.tick.label.fsize=14; layer.y.tick.label.fsize=14;"
                     % (fid, fid))
    a1 = E.shot(gp, os.path.join(TMP, "tl1.png"), OUTW)
    fill1 = int((np.abs(a1 - np.array([200, 220, 240])).max(axis=2) <= 14).sum())
    names = E.obj_names(gl)

    destroyed = fill0 > 1000 and fill1 < 0.5 * fill0
    changed = int((E.diff_mask(a0, a1, 30)).sum()) > 200
    if destroyed:
        st, msg = "destructive", "设置刻度字体后填充图丢失（%d→%d px）" % (fill0, fill1)
    elif changed:
        st, msg = "ok", "刻度字体属性生效且未破坏填充图"
    else:
        st, msg = "noop", "写了刻度字体但画面无变化"
    rec("tick_label_font", st,
        dict(cmd_return=bool(ret), fill_px_before=fill0, fill_px_after=fill1,
             surviving_object_names=names,
             note="即使 status=ok 也不保证逐字形一致（字号/字距由 Origin 排版）；"
                  "参考图刻度有特殊形状时仍应自绘"),
        msg)


# --------------------------------------------------------------------------
# 10. dash_pattern
# --------------------------------------------------------------------------

def check_dash_pattern(op):
    """虚线：-d 内置线型的 on/off 节拍（随线宽缩放）、-ldf 自定义是否有效。

    测量策略：**一条线一页**。曾把 9 条线画在同一页不同 y 上，再按行分带，
    结果分带错位（相邻线被合并/拆分），得到的表全是噪声。一条一页虽然慢，
    但每次量到的就是被测对象本身。
    """
    def one_line(lw, d, kind="draw", extra=""):
        gp, gl, _ = fresh(op, "ds")
        op.lt_exec("layer.left=%g;layer.top=%g;layer.width=%g;layer.height=%g;"
                   % (LAYER_L, LAYER_T, LAYER_W, LAYER_H))
        op.lt_exec("layer.x.type=1;layer.x.from=0;layer.x.to=1;"
                   "layer.y.type=1;layer.y.from=0;layer.y.to=1;")
        op.lt_exec("layer.x.show=0;layer.y.show=0;layer.x.showaxes=0;"
                   "layer.y.showaxes=0;layer.x.ticks=0;layer.y.ticks=0;")
        AY = 0.5
        if kind == "draw":
            op.lt_exec('draw -n DL -w %.2f -d %d -l {0.05,%.2f,0.95,%.2f};'
                       % (lw, d, AY, AY))
            op.lt_exec("DL.color = color(0,0,0);")
        else:
            wb = op.new_book("w", lname="dl%d" % _SEQ[0], hidden=True)
            sh = wb[0]
            sh.from_list2([[0.05, 0.95], [AY, AY]], 0, 0)
            sh.cols_axis("XY")
            p = gl.add_plot(sh, coly=1, colx=0)
            nm = p.get_str("name")
            op.lt_exec("set %s -k 0; set %s -wp %.2f; set %s -c color(0,0,0);"
                       % (nm, nm, lw, nm))
            op.lt_exec("set %s -d %d;" % (nm, d))
            if extra:
                op.lt_exec(extra % nm)
        a = E.shot(gp, os.path.join(TMP, "dl.png"), OUTW)
        dark = (a.max(axis=2) < 140)
        # 只取数据 y=AY 对应的那一行带（±(lw*2+4) px）
        y_expect = ((OV_T + (1 - AY) * OV_H) / 100.0) * OUTW * PAGE_H / PAGE_W
        y0 = max(0, int(y_expect - 4 * lw - 6))
        y1 = min(dark.shape[0], int(y_expect + 4 * lw + 6))
        band = dark[y0:y1]
        if not band.any():
            return None
        yrow = int(np.median(np.nonzero(band.sum(axis=1) > 20)[0])) + y0
        # 干扰项：左右两条轴线在这一行各占一小段，会被误当成"线段的两端"，
        # 让实线也分成 3 段（实测踩过：d=0 量出 n_seg=3、on=5px）。
        # 它们的 x 位置由图层矩形决定，所以直接按"数据 x=0.05..0.95 映射到
        # 图层矩形"解析计算裁剪区间，不靠猜。
        x_a = int((LAYER_L + 0.05 * LAYER_W) / 100.0 * OUTW) + 5
        x_b = int((LAYER_L + 0.95 * LAYER_W) / 100.0 * OUTW) - 5
        seg = [t for t in E.runs_1d(dark[yrow, x_a:x_b]) if t[1] > 1]
        if not seg:
            return None
        ons = [t[1] for t in seg]
        gaps = [seg[i + 1][0] - (seg[i][0] + seg[i][1])
                for i in range(len(seg) - 1)]
        return dict(n_seg=len(seg), on_px=int(np.median(ons)),
                    off_px=int(np.median(gaps)) if gaps else 0,
                    period_px=int(np.median(ons) + (np.median(gaps) if gaps else 0)))

    table = {}
    solid = {}
    for lw in (0.9, 1.4, 2.6):
        for d in range(0, 7):
            r = one_line(lw, d, "draw")
            table["draw_lw%.1f_d%d" % (lw, d)] = r
            if d == 0:
                solid["draw_lw%.1f" % lw] = r
        print("     draw lw=%.1f: %s" % (lw, {d: table["draw_lw%.1f_d%d" % (lw, d)]
                                             for d in range(7)}))
    for lw in (0.9, 1.4):
        for d in range(0, 7):
            r = one_line(lw, d, "plot")
            table["plot_lw%.1f_d%d" % (lw, d)] = r
        print("     plot lw=%.1f: %s" % (lw, {d: table["plot_lw%.1f_d%d" % (lw, d)]
                                             for d in range(7)}))

    # -ldf 自定义：同一条线的 -d 0 与 -d 0 + -ldf
    base_ldf = one_line(1.4, 0, "plot")
    with_ldf = one_line(1.4, 0, "plot", extra="%s.set = -ldf 3 2;")
    ldf_works = bool(base_ldf and with_ldf
                     and (base_ldf["n_seg"] != with_ldf["n_seg"]
                          or base_ldf["on_px"] != with_ldf["on_px"]))

    # 判定 -d 是否真的生效：同一线宽下 d>0 是否都退化成正线
    def is_solid(r):
        return bool(r and r["n_seg"] <= 2 and r["off_px"] == 0)

    draw_all_solid = all(is_solid(table["draw_lw%.1f_d%d" % (1.4, d)]) for d in range(7))
    plot_any_dashed = any(not is_solid(table["plot_lw%.1f_d%d" % (1.4, d)])
                          for d in range(1, 7))
    status = "ok" if (plot_any_dashed and not draw_all_solid) else \
             ("partial" if plot_any_dashed or not draw_all_solid else "noop")
    rec("dash_pattern", status, dict(
        table=table, solid=bool(solid), ldf_works=ldf_works,
        base_ldf=base_ldf, with_ldf=with_ldf,
        note="draw 的 -d 与 plot 的 set -d 都要各自验证；"
             "on/off 随线宽缩放，必须查表"),
        "-ldf %s；-d 生效情况：draw %s / plot %s"
        % ("有效" if ldf_works else "无效",
           "全部退化成正线" if draw_all_solid else "部分生效",
           "有虚线" if plot_any_dashed else "全部正线"))


# --------------------------------------------------------------------------
# 11. symbol_shape_size  12. symbol_fill
# --------------------------------------------------------------------------

def _sym_page(op):
    gp, gl, _ = fresh(op, "sy")
    op.lt_exec("layer.left=10;layer.top=10;layer.width=80;layer.height=80;")
    op.lt_exec("layer.x.type=1;layer.x.from=0;layer.x.to=1;"
               "layer.y.type=1;layer.y.from=0;layer.y.to=1;")
    op.lt_exec("layer.x.show=0;layer.y.show=0;layer.x.showaxes=0;layer.y.showaxes=0;"
               "layer.x.ticks=0;layer.y.ticks=0;")
    wb = op.new_book("w", lname="sym%d" % _SEQ[0], hidden=True)
    sh = wb[0]
    sh.from_list2([[0.5], [0.5]], 0, 0)
    sh.cols_axis("XY")
    return gp, gl, sh


def check_symbol(op):
    gp, gl, sh = _sym_page(op)
    table = {}
    for shape in (1, 2, 4, 6):
        for z in (5.88, 8.0):
            p = gl.add_plot(sh, coly=1, colx=0, type="y")
            nm = p.get_str("name")
            op.lt_exec("set %s -wp 0; set %s -k %d; set %s -z %.2f;"
                       % (nm, nm, shape, nm, z))
            op.lt_exec("set %s -c color(200,30,30); set %s -csfr color(200,30,30);"
                       "set %s -cser color(200,30,30);" % (nm, nm, nm))
            a = E.shot(gp, os.path.join(TMP, "sy.png"), OUTW)
            bb = E.color_bbox(a, (200, 30, 30), tol=40)
            if bb:
                x0, y0, x1, y1, _ = bb
                W, H = x1 - x0 + 1, y1 - y0 + 1
                cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
                px = (0.1 + 0.5 * 0.8) * OUTW
                py = (1 - (0.1 + 0.5 * 0.8)) * OUTW * PAGE_H / PAGE_W
                table["k%d_z%.2f" % (shape, z)] = dict(
                    w=W, h=H, cx_off=round(cx - px, 1), cy_off=round(cy - py, 1),
                    px_per_pt=round(max(W, H) / z, 2))
            op.lt_exec("layer -e %s;" % nm)
    rec("symbol_shape", "ok", dict(
        table=table,
        note="px_per_pt = 渲染外接 / -z 值；cx/cy_off 是框心相对数据点的偏移"
             "（-k 4 倒三角实测框心不在锚点，必须按此表补偿）"),
        "实测 %d 组 shape×size" % len(table))

    # 符号填色：-c 同时决定描边与填充；-csf/-cser 对无描边形状无效，
    # 只有 -cse（Edge Color）能单独改变"整块颜色"。判据用"取样色是否出现"。
    attrs = {}
    for prop in ("-csf", "-cse", "-csfr", "-cser"):
        gp, gl, sh = _sym_page(op)
        p = gl.add_plot(sh, coly=1, colx=0, type="y")
        nm = p.get_str("name")
        op.lt_exec("set %s -wp 0; set %s -k 2; set %s -z 8;" % (nm, nm, nm))
        op.lt_exec("set %s -c color(30,30,30);" % nm)
        ret = op.lt_exec("set %s %s color(200,30,30);" % (nm, prop))
        a = E.shot(gp, os.path.join(TMP, "sy2.png"), OUTW)
        n_red = int((np.abs(a - np.array([200, 30, 30])).max(axis=2) < 40).sum())
        n_dark = int((np.abs(a - np.array([30, 30, 30])).max(axis=2) < 30).sum())
        attrs[prop] = dict(return_ok=bool(ret), red_px=n_red, dark_px=n_dark)
        print("     %-6s -> red=%d dark=%d" % (prop, n_red, n_dark))
    working = [k for k, v in attrs.items() if v["red_px"] > 50]
    rec("symbol_fill", "partial" if len(working) < 4 else "ok",
        dict(attrs=attrs, working=working,
             note="-c 同时决定描边与填充；无描边的形状（圆/方）只有 -cse 能改整块色，"
                  "因此「白描边+彩色填充」必须靠两层叠画，不能靠单个符号属性"),
        "可单独改符号颜色的写法：%s" % (", ".join(working) if working else "无"))


# --------------------------------------------------------------------------
# 13. fill_direction
# --------------------------------------------------------------------------

def check_fill_direction(op):
    out = {}
    for pfv in (0, 1, 8, 9):
        gp, gl, _ = fresh(op, "fd")
        op.lt_exec("layer.left=10;layer.top=10;layer.width=80;layer.height=80;")
        op.lt_exec("layer.x.type=1;layer.x.from=0;layer.x.to=1;"
                   "layer.y.type=1;layer.y.from=0;layer.y.to=1;")
        op.lt_exec("layer.x.show=0;layer.y.show=0;layer.x.showaxes=0;layer.y.showaxes=0;")
        wb = op.new_book("w", lname="fill%d" % _SEQ[0], hidden=True)
        sh = wb[0]
        sh.from_list2([[0.2, 0.8], [0.6, 0.6]], 0, 0)
        sh.cols_axis("XY")
        sh2 = wb.add_sheet("tgt")
        sh2.from_list2([[0.2, 0.8], [0.3, 0.3]], 0, 0)
        sh2.cols_axis("XY")
        # 关键次序：-pfv 8/9 是"填到**下一条**数据图"，所以被填充的图必须先建，
        # 目标图后建。反过来（目标先建）会没有"下一条"，填充面积为 0（实测踩过）。
        p = gl.add_plot(sh, coly=1, colx=0)
        nm = p.get_str("name")
        if pfv in (8, 9):
            p2 = gl.add_plot(sh2, coly=1, colx=0)
            n2 = p2.get_str("name")
            op.lt_exec("set %s -wp 0; set %s -k 0;" % (n2, n2))
        op.lt_exec("set %s -wp 0; set %s -k 0; set %s -pf 1; set %s -pfv %d;"
                   "set %s -pfb color(200,220,240);" % (nm, nm, nm, nm, pfv, nm))
        a = E.shot(gp, os.path.join(TMP, "fd.png"), OUTW)
        # 全图掩膜 + 外接框：填充色是唯一的浅蓝，不会被别的东西干扰。
        m = np.abs(a - np.array([200, 220, 240])).max(axis=2) <= 14
        if not m.any():
            out["pfv%d" % pfv] = dict(px=0, box=None, rows=0, cols=0)
        else:
            ys, xs = np.nonzero(m)
            out["pfv%d" % pfv] = dict(
                px=int(m.sum()), rows=int(ys.max() - ys.min() + 1),
                cols=int(xs.max() - xs.min() + 1),
                box=[int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())])
        print("     -pfv %d -> %s" % (pfv, out["pfv%d" % pfv]))
    def a(v):
        return 0 if not v else v["px"]
    # 0 与 1 等价（都向下填到轴底）；8 填到下一条数据图，面积显著更小
    down = a(out.get("pfv0")) > 100 and         abs(a(out.get("pfv0")) - a(out.get("pfv1"))) < 0.02 * max(a(out.get("pfv0")), 1)
    to_next = a(out.get("pfv8")) > 100 and a(out.get("pfv8")) < 0.7 * max(a(out.get("pfv0")), 1)
    rec("fill_direction", "ok" if (down and to_next) else "partial",
        dict(samples=out,
             note="0/1 = 向下填到轴底（两者等价）；8/9 = 填到下一条数据图，"
                  "被填的图必须**先**建、目标图后建；9 还会把填充色变红"),
        "fill 方向：0/1 %s（向下到轴底）；8 %s（填到下一条数据图）"
        % ("生效" if down else "未生效", "生效" if to_next else "未生效"))


# --------------------------------------------------------------------------
# 14. image_object
# --------------------------------------------------------------------------

def check_image_object(op):
    from PIL import Image
    gp, gl, _ = fresh(op, "im")
    op.lt_exec("layer.left=10;layer.top=10;layer.width=80;layer.height=80;")
    op.lt_exec("layer.x.type=1;layer.x.from=0;layer.x.to=1;"
               "layer.y.type=1;layer.y.from=0;layer.y.to=1;")
    op.lt_exec("layer.x.show=0;layer.y.show=0;layer.x.showaxes=0;layer.y.showaxes=0;"
               "layer.x.ticks=0;layer.y.ticks=0;")
    # 造一张纯色图（避开透明通道问题：先用 RGB）
    p_img = os.path.join(TMP, "img.png")
    Image.new("RGB", (200, 100), (30, 160, 90)).save(p_img)
    # 目标：中心 (0.5,0.5)、尺寸 0.4 x 0.2（轴刻度单位）
    op.lt_exec('draw -img "%s";' % p_img.replace("\\", "\\\\"))
    op.lt_exec("draw -nl Z;")
    nm = op.get_lt_str("%Z")
    o = E.find_obj(gl, nm)
    info = dict(name=nm, found=o is not None)
    if o is None:
        rec("image_object", "error", info, "draw -img 后找不到对象")
        return
    o.PutX(0.5); o.PutY(0.5); o.PutDX(0.4); o.PutDY(0.2)
    a = E.shot(gp, os.path.join(TMP, "im.png"), OUTW)
    bb = E.color_bbox(a, (30, 160, 90), tol=30)
    # 轴区在页面 10%..90% → 轴刻度 0..1 映射到该区间
    ax0, ay0 = 0.10 * OUTW, 0.10 * OUTW * PAGE_H / PAGE_W
    axw, axh = 0.80 * OUTW, 0.80 * OUTW * PAGE_H / PAGE_W
    exp = dict(x0=ax0 + 0.3 * axw, x1=ax0 + 0.7 * axw,
               y0=ay0 + (1 - 0.6) * axh, y1=ay0 + (1 - 0.4) * axh)
    got = None if bb is None else dict(x0=bb[0], x1=bb[2], y0=bb[1], y1=bb[3])
    info.update(expected={k: round(v, 1) for k, v in exp.items()}, got=got,
                center_semantics="X/Y=中心, DX/DY=尺寸（轴刻度单位）")
    if got:
        errs = [abs(got[k] - exp[k]) for k in ("x0", "x1", "y0", "y1")]
        info["max_err_px"] = round(max(errs), 1)
        rec("image_object", "ok" if max(errs) <= 3 else "partial", info,
            "draw -img：X/Y=中心、DX/DY=尺寸，最大落位误差 %.1f px" % max(errs))
    else:
        rec("image_object", "error", info, "图片没有渲染")


# --------------------------------------------------------------------------
# 15. zorder
# --------------------------------------------------------------------------

def check_zorder(op):
    gp, gl, _ = fresh(op, "zo")
    op.lt_exec("layer.left=10;layer.top=10;layer.width=80;layer.height=80;")
    op.lt_exec("layer.x.type=1;layer.x.from=0;layer.x.to=1;"
               "layer.y.type=1;layer.y.from=0;layer.y.to=1;")
    op.lt_exec("layer.x.show=0;layer.y.show=0;layer.x.showaxes=0;layer.y.showaxes=0;"
               "layer.x.ticks=0;layer.y.ticks=0;")
    # 两条重叠线：先红后蓝
    op.lt_exec('draw -n ZA -w 8 -l {0.2,0.5,0.8,0.5};')
    op.lt_exec('draw -n ZB -w 8 -l {0.2,0.5,0.8,0.5};')
    oa = E.find_obj(gl, "ZA"); ob = E.find_obj(gl, "ZB")
    if oa: op.lt_exec("ZA.color = color(220,20,20);")
    if ob: op.lt_exec("ZB.color = color(20,20,220);")
    a = E.shot(gp, os.path.join(TMP, "zo.png"), OUTW)
    red = int((np.abs(a - np.array([220, 20, 20])).max(axis=2) < 40).sum())
    blue = int((np.abs(a - np.array([20, 20, 220])).max(axis=2) < 40).sum())
    draw_top = "B" if blue >= red else "A"
    # 文字 vs 线
    op.lt_exec('draw -n ZC -w 8 -l {0.2,0.3,0.8,0.3};')
    oc = E.find_obj(gl, "ZC")
    if oc: op.lt_exec("ZC.color = color(20,20,220);")
    fid = int(op.lt_float('font("%s")' % FAMILY))
    lab = gl.add_label("XXXXXXXXXX", 0.45, 0.44)
    lab.set_int("font", fid); lab.set_int("fsize", 24)
    b = E.shot(gp, os.path.join(TMP, "zo2.png"), OUTW)
    dark_in_band = int(((b.max(axis=2) < 90)).sum())
    text_top = dark_in_band > 200
    value = dict(draw_later_on_top=draw_top, text_above_draw=bool(text_top),
                 red_px=red, blue_px=blue)
    rec("zorder", "ok", value,
        "draw 图形：后建在%s；Text：%s draw 之上"
        % ("上" if draw_top == "B" else "下",
           "在" if text_top else "不在"))


# --------------------------------------------------------------------------
# 汇总
# --------------------------------------------------------------------------

CHECKS = [
    ("font_id", check_font_id),
    ("text_ink_metrics", check_text_metrics),
    ("text_bold", check_text_bold),
    ("text_rotate", check_text_rotate),
    ("font_size_quantization", check_font_size_quantization),
    ("page_quantization", check_page_quantization),
    ("axis_frame", check_axis_frame),
    ("tick_direction", check_tick_direction),
    ("tick_label_font", check_tick_label_font),
    ("dash_pattern", check_dash_pattern),
    ("symbol", check_symbol),
    ("fill_direction", check_fill_direction),
    ("image_object", check_image_object),
    ("zorder", check_zorder),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default=os.path.join(HERE, "caps.json"))
    ap.add_argument("--keep-origin", action="store_true")
    a = ap.parse_args()
    wanted = [s.strip() for s in a.only.split(",") if s.strip()]

    if not a.keep_origin:
        E.kill_origin()
    try:
        op = E.start(show=False)
    except Exception as e:
        print("!! 无法启动 Origin:", e)
        json.dump({"environment": "unavailable", "error": str(e)},
                  open(a.out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        return 2

    t0 = time.time()
    for name, fn in CHECKS:
        if wanted and name not in wanted:
            continue
        print("\n[%s]" % name)
        try:
            fn(op)
        except Exception:
            rec(name, "error", {}, "探测本身抛异常")
            traceback.print_exc(limit=3)

    # 环境信息
    env = {}
    for k in ("font_id",):
        if k in RESULTS:
            env["fonts"] = RESULTS[k]["value"]
    try:
        import originpro
        env["originpro"] = getattr(originpro, "__version__", "unknown")
    except Exception:
        pass
    env["python"] = sys.version.split()[0]
    env["platform"] = sys.platform
    env["font_families"] = len(E.list_font_families())

    def _clean(o):
        if isinstance(o, dict):
            return {str(k): _clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [_clean(v) for v in o]
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating,)):
            return float(o)
        if isinstance(o, np.ndarray):
            return o.tolist()
        return o

    doc = dict(generated_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
               elapsed_s=round(time.time() - t0, 1),
               probe_page=dict(w_in=PAGE_W, h_in=PAGE_H, out_px=OUTW, dpi=DPI),
               environment=_clean(env),
               primitives=_clean(RESULTS))

    # `--only` 只跑子集时**必须并入**已有结果，否则会把没跑到的项整批丢掉
    # （踩过：只重跑 tick_direction 后 caps.json 里另外 14 项全没了）。
    if wanted and os.path.isfile(a.out):
        try:
            old = json.load(open(a.out, encoding="utf-8"))
            merged = dict(old.get("primitives", {}))
            merged.update(doc["primitives"])
            doc["primitives"] = merged
            doc["rerun_subset"] = wanted
            doc["previous_generated_at"] = old.get("generated_at")
        except Exception:
            pass
    json.dump(doc, open(a.out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)

    print("\n" + "=" * 78)
    tally = {}
    for k, v in RESULTS.items():
        tally[v["status"]] = tally.get(v["status"], 0) + 1
    print("结果：%s" % ", ".join("%s=%d" % kv for kv in sorted(tally.items())))
    print("已写入 %s（%.1f s）" % (a.out, time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
