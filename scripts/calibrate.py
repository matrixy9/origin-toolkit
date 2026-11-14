# -*- coding: utf-8 -*-
"""calibrate.py —— 在目标机上生成/校正 env.json（构建期使用的跨图参数）。

分工：
    probe_capability.py -> caps.json   某条写法**能不能用**（ok/noop/destructive）
    calibrate.py        -> env.json    **具体数值**（字体 id、锚点残差、像素比…）

为什么两者分开：
    "能不能用"决定代码走哪条分支；"数值多少"决定落位准不准。前者随版本变，
    后者随字体/DPI/页面尺寸变。混在一起会导致"换页面尺寸就得重跑全部探针"。

用法：
    python calibrate.py                 # 用当前环境生成 env.json
    python calibrate.py --caps caps.json  # 同时把 caps.json 的结论并进去
    python calibrate.py --dpi 600 --page 12.34x10.19
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import envlib as E                                            # noqa: E402
import figkit as K                                            # noqa: E402

DEFAULT_PAGE = (12.3417, 10.1883)   # in；7405x6113 @600dpi（Fig_R3 的页面）
OUTW = 2400                         # 导出像素宽（标定用，不必等于目标图）
FAMILY = "Times New Roman"


def anchor_px(ax, ay, ov, out_w, page_w, page_h):
    ol, ot, ow, oh = ov
    fx = (ol + ax * ow) / 100.0
    fy = (ot + (1.0 - ay) * oh) / 100.0
    return fx * out_w, fy * out_w * page_h / page_w


def _sha16(path):
    """字体文件 SHA256 前 16 位（envcheck 用来判断字体是否换过）。"""
    import hashlib
    if not path or not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _win_build():
    import platform
    if not sys.platform.startswith("win"):
        return None
    try:
        return platform.version() or None
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--caps", default="")
    ap.add_argument("--out", default=os.path.join(HERE, "env.json"))
    ap.add_argument("--page", default="%gx%g" % DEFAULT_PAGE)
    ap.add_argument("--outw", type=int, default=0,
                    help="导出像素宽；0 = 按 --dpi 反算（推荐，保持与目标图同精度）")
    ap.add_argument("--dpi", type=float, default=600.0)
    ap.add_argument("--family", default=FAMILY)
    ap.add_argument("--keep-origin", action="store_true")
    a = ap.parse_args()

    pw, ph = [float(v) for v in a.page.lower().split("x")]
    # 关键：标定必须在**与目标图相同的 dpi** 下做。低 dpi 下墨迹只有几十像素，
    # 抗锯齿边缘占比过大，量出的 width_ratio / dy 斜率会系统性偏掉
    # （实测 194dpi 得 slope=0.64，600dpi 得 1.94）。
    outw = a.outw if a.outw else int(round(pw * a.dpi))
    dpi = outw / pw
    ov = (-3.0, -3.0, 106.0, 106.0)

    if not a.keep_origin:
        E.kill_origin()
    op = E.start(show=False)

    env = dict(
        generated_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
        calib_page=dict(w_in=pw, h_in=ph, out_px=outw, dpi=dpi),
        overlay_margin_pct=3.0,
        notes=[],
    )

    # ---------------- 1. 字体 id ----------------
    fid = int(op.lt_float('font("%s")' % a.family))
    env["font"] = dict(
        family=a.family,
        id=fid,
        file_regular=E.find_font_file(a.family, False),
        file_bold=E.find_font_file(a.family, True),
        id_lookup='op.lt_float(\'font("<family>")\')',
        warning="font(name,1) 不是有效形式（返回垃圾值），粗体只能用富文本 \\b(...)",
        # 下面两项是 **envcheck.py 的离线指纹证据**：换机几乎必变，
        # 而字体 id / dpi 离线复算不出来（照抄记录值等于自证）。
        sha256_16=_sha16(E.find_font_file(a.family, False)),
        windows_build=_win_build(),
    )
    print("font %s -> id=%d  reg=%s" % (a.family, fid, env["font"]["file_regular"]))

    # ---------------- 2. 文字墨迹模型 ----------------
    # **必须用多个字串量，不能用单一字串**。
    # 早期只量 "Hg"，得出"锚点→墨迹 dx≈2px 固定 / dy≈1.94·fs"的结论，
    # 换到 "100"（dx 实测 +11px）或 "jog peak"（dx 实测 -6.6px）就全错。
    # 真值是：Origin 的锚点就是**行框左上角**，与 PIL 的行框定义一致，
    # 所以
    #     ink_left - anchor = PIL.ox + residual_x
    #     ink_top  - anchor = PIL.oy + residual_y
    # residual 才是常数（本机实测 x≈-0.6px、y=+1.5px @600dpi）。
    gp, gl, info = E.new_page(op, "cal_txt", pw, ph)
    ov = K.overlay_axes(3.0)
    AX, AY = 0.30, 0.60
    ax_px = (ov.left + AX * ov.width) / 100.0 * outw
    ay_px = (ov.top + (1.0 - AY) * ov.height) / 100.0 * outw * ph / pw
    reg_file = env["font"]["file_regular"]
    bold_file = env["font"]["file_bold"] or reg_file
    # 覆盖窄串/宽串/负 ox（j 起笔）/大写/带上标/粗体，专门抓"常数模型"的破绽
    probes = [("0", 12), ("100", 12), ("1.5", 11), ("Hg", 12), ("jog peak", 10),
              ("Time (min)", 13), ("TEMPERATURE", 13), ("x²+y²", 10),
              ("Fig. 3", 16), ("8", 24)]
    rows = []
    for text, fs in probes:
        for bold in ((False, True) if text == "Fig. 3" else (False,)):
            body = K.rich_text(text, [True]) if bold else text
            base = E.shot(gp, os.path.join(HERE, "_cal0.png"), outw)
            lab = gl.add_label(body, AX, AY)
            lab.set_int("font", fid)
            lab.set_int("fsize", int(round(fs)))
            cur = E.shot(gp, os.path.join(HERE, "_cal1.png"), outw)
            bb = E.ink_bbox(E.diff_mask(base, cur, 30))
            lab.remove()
            if bb is None:
                continue
            x0, y0, x1, y1, _ = bb
            # 用 `K.ink()` 而不是 `raw_ink()`：前者会把 width_ratio 等标定
            # 比值算进去，与 figkit 运行时**同源**。用 raw_ink 会让粗体
            # resid_x 相差 0.84px（实测 raw 给 -0.64、真值 +0.20），
            # 因为粗体字体文件与常规的 advance/ink 关系不同。
            ik = K.raw_ink(text, fs, bold_file if bold else reg_file, dpi)
            # 注意这里**必须用 raw_ink**：此刻 env["text"] 还没建好，
            # K.ink() 需要 width_ratio 等标定值（循环依赖）。
            # 由此带来的 0.84px 系统差会在下面的 residual 里被吸收掉，
            # 因为 figkit 运行时也用同一套 raw 度量 + residual。
            rows.append(dict(
                text=text, fs=fs, bold=bold,
                origin_w=int(x1 - x0 + 1), origin_h=int(y1 - y0 + 1),
                ink_left_minus_anchor=round(x0 - ax_px, 2),
                ink_top_minus_anchor=round(y0 - ay_px, 2),
                pil_ox=ik["ox"], pil_oy=ik["oy"],
                resid_x=round((x0 - ax_px) - ik["ox"], 2),
                resid_y=round((y0 - ay_px) - ik["oy"], 2),
            ))
            print("     %-14r fs=%2d b=%d ink-anchor=(%+6.1f,%+6.1f) PIL=({%+5.1f},{%+5.1f}) "
                  "resid=(%+.1f,%+.1f)"
                  % (text, fs, bold, x0 - ax_px, y0 - ay_px,
                     ik["ox"], ik["oy"], rows[-1]["resid_x"], rows[-1]["resid_y"]))
    if not rows:
        print("!! 文字标定失败")
        return 2

    reg_rows = [r for r in rows if not r["bold"]]
    bold_rows = [r for r in rows if r["bold"]]

    def med(v):
        return float(np.median(v))

    def resid(rs, key, base):
        v = [r[key] for r in rs]
        m = med(v)
        return m, max(abs(x - m) for x in v)

    # 常规与粗体**必须分开**：富文本 \B() 会加粗笔画，墨迹向上扩张，
    # 实测常规 resid_y=+1.5px 而粗体是 +4.5px（同一 16pt 字串）。
    rx, sx = resid(reg_rows, "resid_x", 0.0)
    ry, sy = resid(reg_rows, "resid_y", 0.0)
    # 粗体的水平残差**单独量**：粗体行框从富文本括号内侧起算，与纯文本不同源。
    # 实测 dx - PIL.ox = -1.00（4 个字串/字号精确吻合），与常规的 -0.64 不同。
    rxb, sxb = (resid(bold_rows, "resid_x", 0.0) if bold_rows else (rx, 0.0))
    ryb, syb = resid(bold_rows, "resid_y", 0.0) if bold_rows else (ry, 0.0)
    # 大字号会额外偏一点（实测 24pt 比 16pt 多 1px），记录极值供 known-limits 引用
    big = [r for r in reg_rows if r["fs"] >= 20]
    big_extra = (med([r["resid_y"] for r in big]) - ry) if big else 0.0
    wr_reg = med([r["origin_w"] / K.raw_ink(r["text"], r["fs"], reg_file, dpi)["w"]
                  for r in reg_rows])
    wr_bold = (med([r["origin_w"] / K.raw_ink(r["text"], r["fs"], bold_file, dpi)["w"]
                    for r in bold_rows]) if bold_rows else None)
    env["text_width_ratio"] = dict(regular=wr_reg, bold=wr_bold)

    # `raw_ink` 与 `figkit.ink()` 的 ox 不完全一致：后者对多行会把
    # width_ratio 乘进去，且粗体字体文件的 ink 边界另有 1px 级差异。
    # 这里把差量显式补到 residual 上，保证 build 期（走 figkit.ink）对准。
    def _ox_gap(txt, fs, bold):
        a = K.raw_ink(txt, fs, bold_file if bold else reg_file, dpi)["ox"]
        b = pil_ox_ref(txt, fs, bold)
        return b - a

    def pil_ox_ref(txt, fs, bold):
        path = bold_file if bold else reg_file
        px = max(1, int(round(fs * dpi / 72.0)))
        from PIL import Image, ImageDraw
        fo = K._pil_font(path, px)
        W, H = int(px * (len(txt) + 4)), int(px * 3)
        img = Image.new("L", (max(W, 8), max(H, 8)), 255)
        ImageDraw.Draw(img).text((px, px), txt, font=fo, fill=0)
        a = np.asarray(img) < 128
        if not a.any():
            return 0.0
        return float(np.nonzero(a)[1].min() - px)

    gaps_r = [_ox_gap(r["text"], r["fs"], False) for r in reg_rows]
    gaps_b = [_ox_gap(r["text"], r["fs"], True) for r in bold_rows] or [0.0]
    rx_adj = rx + med(gaps_r)
    rxb_adj = rxb + med(gaps_b)


    env["text"] = dict(
        # **核心模型**：Origin 的锚点 = 行框左上角（与 PIL 行框定义一致），
        # 因此 ink_left = anchor + PIL.ox + residual_x
        #      ink_top  = anchor + PIL.oy + residual_y
        # residual 才是真正的常数；"锚点→墨迹"本身随字串剧烈变化
        # （实测 "jog peak" 的 ox 是 -6px，"100" 是 +12px）。
        residual_x_px=round(rx_adj, 2),
        residual_y_px=round(ry, 2),
        residual_x_bold_px=round(rxb_adj, 2),
        residual_y_bold_px=round(ryb, 2),
        residual_spread_px=[round(max(sx, sxb), 2), round(max(sy, syb), 2)],
        # 水平方向不能用 PIL 的 ox：粗体经富文本 `\B()` 后行框从括号内侧起算，
        # 与纯文本度量不同源。实测"墨迹左缘 - 锚点"在常规/粗体下都恒为 +1px。

        residual_large_fs_extra_y_px=round(big_extra, 2),
        residual_large_fs_threshold=20,
        width_ratio_regular=round(wr_reg, 4),
        width_ratio_bold=round(wr_bold, 4) if wr_bold else None,
        height_ratio_regular=1.0,
        height_ratio_bold=1.0,
        metric_source="pil_render_ink",
        formula=("ink_left = anchor_px + PIL.ox + residual_x_px; "
                 "ink_top = anchor_px + PIL.oy + residual_y_px"),
        samples=rows,
        obsolete_note=("旧模型 ink_top = 1.94*fs + 0.1 只在量 'Hg' 这类字串时成立，"
                       "换字串必错（ox 可正可负，跨度 ±12px）"),
    )
    print("text model: ink = anchor + PIL.o + residual;  regular (%+.2f, %+.2f)"
          "  bold (%+.2f, %+.2f)  spread=(%.2f, %.2f)"
          % (rx, ry, rxb, ryb, sx, sy))
    print("            Wratio reg=%.4f bold=%s  large-fs extra dy=%+.2f"
          % (wr_reg, "%.4f" % wr_bold if wr_bold else "-", big_extra))

    # ---------------- 3. 字号量化 ----------------
    q = []
    for fs in (11.0, 11.2, 11.5, 11.8, 12.0):
        base = E.shot(gp, os.path.join(HERE, "_cal2.png"), outw)
        lab = gl.add_label("Hg", AX, AY)
        lab.set_int("font", fid)
        lab.set_float("fsize", fs)
        cur = E.shot(gp, os.path.join(HERE, "_cal3.png"), outw)
        bb = E.ink_bbox(E.diff_mask(base, cur))
        lab.remove()
        q.append(dict(fs=fs, h=None if bb is None else int(bb[3] - bb[1] + 1)))
    env["font"]["size_quantization"] = dict(
        samples=q,
        distinct_heights=len(set(x["h"] for x in q if x["h"])),
        note="字号只能按整数 pt 生效时，不同 fs 会渲染出相同墨迹高",
    )
    print("size quantization:", [x["h"] for x in q])

    # ---------------- 4. 旋转 90° 的墨迹偏移 ----------------
    base = E.shot(gp, os.path.join(HERE, "_cal4.png"), outw)
    lab = gl.add_label("Temperature", AX, AY)
    lab.set_int("font", fid)
    lab.set_int("fsize", 13)
    lab.set_int("rotate", 90)
    cur = E.shot(gp, os.path.join(HERE, "_cal5.png"), outw)
    bb = E.ink_bbox(E.diff_mask(base, cur))
    lab.remove()
    if bb is None:
        env["text"]["rotate90"] = None
    else:
        x0, y0, x1, y1, _ = bb
        W, H = x1 - x0 + 1, y1 - y0 + 1
        # 旋转后：墨迹中心相对锚点的位置（用于"按中心定位竖排标题"）
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        env["text"]["rotate90"] = dict(
            ink_w=W, ink_h=H,
            center_dx_px=round(cx - ax_px, 2),
            center_dy_px=round(cy - ay_px, 2),
            note="竖排标题按墨迹中心定位时，用这两个偏移反推锚点",
        )
        print("rotate90: ink %dx%d  center offset (%+.1f, %+.1f)"
              % (W, H, cx - ax_px, cy - ay_px))

    # ---------------- 4b. 符号（marker）尺寸标定 ----------------
    # `-z N` 到像素直径不是 1:1，且不同形状的"框心"相对锚点有偏移
    # （R3 的倒三角就必须补偿）。这两项都是构建期直接要用的数。
    sym = {}
    from PIL import Image as _Im
    # shape code 实测：0 = **不画符号**（整块消失），1 = 空心方，2 = 实心方/圆，
    # 3 与 4 都是上三角（2px 宽度差异），5 = 下三角，6 = 空心圆，7 = 实心圆。
    # 所以"方"要用 1 或 2，"圆"要用 7；k=0 是陷阱。
    for shape, kcode in (("circle", 7), ("square", 2), ("triangle_up", 3),
                         ("triangle_down", 5)):
        gp2, gl2, _ = E.new_page(op, "cal_sym_%s" % shape, pw, ph)
        gp2.activate()
        op.lt_exec("win -a %s;" % gp2.name)
        # 图层必须收在页面内并隐藏轴，否则量到的是**轴框**（实测 3748px）
        op.lt_exec("layer.left=20;layer.top=20;layer.width=60;layer.height=60;")
        op.lt_exec("layer.x.show=0;layer.y.show=0;"
                   "layer.x.showaxes=0;layer.y.showaxes=0;"
                   "layer.x.ticks=0;layer.y.ticks=0;")
        wb2 = op.new_book("w", lname="calsym_%s" % shape, hidden=True)
        sh2 = wb2[0]
        sh2.from_list2([[0.5], [0.5]], 0, 0)
        sh2.cols_axis("XY")
        p2 = gl2.add_plot(sh2, coly=1, colx=0, type="y")
        nm2 = p2.get_str("name")
        op.lt_exec("set %s -wp 0; set %s -k %d; set %s -z 8;"
                   "set %s -c color(20,20,20);" % (nm2, nm2, kcode, nm2, nm2))
        a2 = E.shot(gp2, os.path.join(HERE, "_cs.png"), outw)
        # 必须按**颜色**取掩膜并裁掉轴框：`showaxes=0` 只去掉轴标题，
        # 轴线本身仍然绘制（实测整幅掩膜给出 4891x4076，就是图层框）。
        m2 = K.color_mask(a2, (20, 20, 20), tol=90)
        cx2 = (20.0 + 0.5 * 60.0) / 100.0 * outw
        cy2 = (20.0 + 0.5 * 60.0) / 100.0 * outw * ph / pw
        half = int(outw * 0.10)          # 只看中心 ±10% 宽，彻底避开轴线
        bb2 = K.bbox(m2[int(cy2 - half):int(cy2 + half),
                        int(cx2 - half):int(cx2 + half)])
        if bb2:
            bb2 = (bb2[0] + int(cx2 - half), bb2[1] + int(cy2 - half),
                   bb2[2] + int(cx2 - half), bb2[3] + int(cy2 - half), bb2[4])
        if bb2:
            x0, y0, x1, y1, n2 = bb2
            sym[shape] = dict(shape_code=kcode, ink_w=x1 - x0 + 1, ink_h=y1 - y0 + 1,
                              off_x=round((x0 + x1) / 2.0 - cx2, 2),
                              off_y=round((y0 + y1) / 2.0 - cy2, 2),
                              px_per_pt=round((x1 - x0 + 1) / 8.0, 4))
            print("     marker %-14s -k %d -> %dx%d px  centre offset (%+.1f, %+.1f)"
                  % (shape, kcode, x1 - x0 + 1, y1 - y0 + 1,
                     sym[shape]["off_x"], sym[shape]["off_y"]))
    # 全码表单独扫一遍（只量尺寸与中心偏移，用来判断哪些码可用）
    codes = {}
    for k in range(0, 12):
        gp3, gl3, _ = E.new_page(op, "cal_k%d" % k, pw, ph)
        gp3.activate()
        op.lt_exec("win -a %s;" % gp3.name)
        op.lt_exec("layer.left=20;layer.top=20;layer.width=60;layer.height=60;")
        op.lt_exec("layer.x.showaxes=0;layer.y.showaxes=0;"
                   "layer.x.ticks=0;layer.y.ticks=0;")
        wb3 = op.new_book("w", lname="calk%d" % k, hidden=True)
        sh3 = wb3[0]
        sh3.from_list2([[0.5], [0.5]], 0, 0)
        sh3.cols_axis("XY")
        p3 = gl3.add_plot(sh3, coly=1, colx=0, type="y")
        nm3 = p3.get_str("name")
        op.lt_exec("set %s -wp 0; set %s -k %d; set %s -z 8;"
                   "set %s -c color(20,20,20);" % (nm3, nm3, k, nm3, nm3))
        a3 = E.shot(gp3, os.path.join(HERE, "_ck.png"), outw)
        m3 = K.color_mask(a3, (20, 20, 20), tol=90)
        ccx = int(0.5 * outw)
        ccy = int(0.5 * outw * ph / pw)
        hh = int(outw * 0.10)
        b3 = K.bbox(m3[ccy - hh:ccy + hh, ccx - hh:ccx + hh])
        codes[k] = None if not b3 else dict(
            w=b3[2] - b3[0] + 1, h=b3[3] - b3[1] + 1,
            off_x=round((b3[0] + b3[2]) / 2.0 + ccx - hh - ccx, 1),
            off_y=round((b3[1] + b3[3]) / 2.0 + ccy - hh - ccy, 1))
        if not b3:
            print("     shape code %2d -> （不画符号）" % k)

    env["marker"] = dict(
        shape_code_table=codes,
        samples=sym,
        pt_to_px=round(med([v["px_per_pt"] for v in sym.values()]), 4) if sym else None,
        note="shape code 0 = 不画符号（陷阱）；框心相对锚点有偏移"
             "（上三角 +13px 最明显，这就是 R3 需要 MARKER_DY 的原因）；"
             "-z 是 pt 直径，px = -z * pt_to_px（不是 1:1）",
    )

    # ---------------- 5. 页面尺寸量化 ----------------
    samples = []
    for target in (pw, pw + 0.013, pw + 0.007, round(pw - 0.05, 3)):
        _gp, _gl, info2 = E.new_page(op, "cal_pg_%d" % len(samples), target, ph)
        samples.append(dict(target_in=target, got_in=round(float(info2["w_in"]), 5),
                            attempts=info2["attempts"]))
    steps = [abs(s["got_in"] - s["target_in"]) for s in samples]
    env["page"] = dict(
        requested=[pw, ph],
        achieved_w_in=round(float(info["w_in"]), 5),
        achieved_h_in=round(float(info["h_in"]), 5),
        quant_samples=samples,
        max_delta_in=round(max(steps), 5),
        note="页面尺寸取整会导致导出像素高度可能比目标少 1 行；"
             "宽度用 save_fig(width=...) 固定，高度由纵横比推出",
    )
    print("page: got %.5f x %.5f in (max delta %.5f)"
          % (info["w_in"], info["h_in"], max(steps)))

    # ---------------- 6. 像素换算常数 ----------------
    # **不写 page_px**：那是本次标定用的那张页面的尺寸（旧值 7405×6113 是 R3 的页面），
    # 不是"本机常数"。留在 env.json 里会被误当成通用量——有人照着它算坐标就全错。
    # 页面像素一律由 profile.json 的 canvas 给出。
    env["units"] = dict(
        dpi=dpi,
        px_per_pt=dpi / 72.0,
        note="所有 pt→px、页面%→px 都用这里的 dpi，不要写死 600；"
             "页面像素尺寸属于具体图，见 profile.json 的 canvas",
    )
    print("units: dpi=%.3f  px_per_pt=%.4f（页面像素尺寸不写入，属具体图）"
          % (dpi, env["units"]["px_per_pt"]))

    # ---------------- 7. 并入 caps ----------------
    if a.caps and os.path.isfile(a.caps):
        caps = json.load(open(a.caps, encoding="utf-8"))
        env["capabilities"] = {
            k: dict(status=v.get("status"), note=v.get("note"))
            for k, v in caps.get("primitives", {}).items()
        }
        env["capabilities_source"] = os.path.abspath(a.caps)
        # 把"可用的写法"提炼成构建期直接读的开关
        prim = caps.get("primitives", {})
        env["use"] = dict(
            text_bold="rich_text" if prim.get("text_bold", {}).get("status") == "ok" else "none",
            text_rotate=prim.get("text_rotate", {}).get("status") == "ok",
            axis_thickness_native=prim.get("axis_frame", {}).get("status") == "ok",
            tick_labels_native=prim.get("tick_direction", {}).get("status") == "ok",
            symbol_fill_attr=(",".join(prim.get("symbol_fill", {}).get("value", {})
                                       .get("working", [])) or None),
            fill_to_next=prim.get("fill_direction", {}).get("status") == "ok",
            custom_dash=bool(prim.get("dash_pattern", {}).get("value", {})
                             .get("ldf_works")),
        )
        print("使用开关:", json.dumps(env["use"], ensure_ascii=False))

    # ---------------- 8. 清理 ----------------
    for fn in ("_cal0.png", "_cal1.png", "_cal2.png", "_cal3.png",
               "_cal4.png", "_cal5.png"):
        p = os.path.join(HERE, fn)
        if os.path.isfile(p):
            os.remove(p)

    json.dump(env, open(a.out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("\n写入 %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
