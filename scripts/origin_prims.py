# -*- coding: utf-8 -*-
"""origin_prims.py —— Origin 对象写入层（需要活的 Origin 实例）。

`figkit` 只做算术；这里做"把算好的数写成 Origin 对象"，并记住已经踩过的坑。

## 这一层为什么必要

两个已完成案例各自在 build 脚本里重复实现了同一批原语
（`rect` / `dline` / `hline` / `dimage` / `find_obj`），且**层序规则全部
靠注释口口相传**。规则本身是反直觉的：

    draw 图形（线/矩形/图片）：**后建的在下面**
    Text / Label：**后建的在上面**
    Layer：后建在上面
    图形对象 vs 数据图：图形对象**恒在数据图之上**

任何一处写反，图就会"看起来差不多但细节全错"，而模型看不见图，只能靠
像素差分数值发现。所以这些规则必须集中在代码里，不能留在注释里。

## 命名

每个对象都要**显式命名**，因为：
  1. `GraphObjects["name"]` 在本版恒返回 None，只能靠名字遍历找；
  2. M2（补丁）模式必须能定位到"要改的那一个对象"；
  3. 对象清单（inventory）是补丁"证明没动别的"的唯一手段。
"""
from __future__ import annotations

import os

import numpy as np

import figkit as K
import envlib as E

_TMPDIR = os.environ.get("TEMP", ".")


# ==========================================================================
# 对象检索
# ==========================================================================

def _raw(layer):
    """取底层 COM 层。

    originpro 的高层 `GLayer` **不暴露** `GraphObjects` / `GetPage`
    （实测 AttributeError）。底层在 `layer.obj`（`OriginExt.GraphLayer`），
    所有对象级操作都要走它。写错层是这批代码第一次跑就全崩的原因。
    """
    return getattr(layer, "obj", layer)


def find_obj(layer, name: str):
    """按名字找图对象。

    `GraphObjects["name"]` 在本版恒返回 None（实测），必须遍历；
    `GraphObjects("name")`（`__call__`）在部分版本可用，作为兜底。
    """
    raw = _raw(layer)
    try:
        for o in raw.GraphObjects:
            if o.GetName() == name:
                return o
    except Exception:
        pass
    try:
        return raw.GraphObjects(name)
    except Exception:
        return None


def obj_names(layer):
    out = []
    try:
        for o in _raw(layer).GraphObjects:
            out.append(o.GetName())
    except Exception:
        pass
    return out


def _set_name(o, name: str):
    """给对象改名。底层是 `PutName`，高层封装有的用 `SetName`，都没有就放弃。"""
    for fn in ("PutName", "SetName"):
        f = getattr(o, fn, None)
        if f:
            try:
                f(name)
                return True
            except Exception:
                pass
    try:
        o.name = name
        return True
    except Exception:
        return False


def last_draw_name(op) -> str:
    """`draw ... ; draw -nl Z;` 之后用 `%Z` 取回刚建对象的名字。"""
    return op.get_lt_str("%Z")


def inventory(layer) -> dict:
    """对象清单：{类型: 数量} + 名字列表。

    M2 补丁的验收必需：改前改后各存一份，diff 必须**只**包含目标对象。
    """
    lines = [n for n in obj_names(layer)]
    by_kind = {}
    try:
        for o in _raw(layer).GraphObjects:
            try:
                k = o.GetType()
            except Exception:
                k = "?"
            by_kind[str(k)] = by_kind.get(str(k), 0) + 1
    except Exception:
        pass
    return dict(total=len(lines), names=sorted(lines), by_type=by_kind)


# ==========================================================================
# 基础 draw 原语
# ==========================================================================

def _n_layers(op, gp=None):
    """页面图层数。`GPage` 上**没有** `get_int`（实测 AttributeError），
    必须走 LabTalk `page.nlayers`。"""
    return int(op.lt_float("page.nlayers"))


def _layer_index(op, layer):
    """图层对象 -> 页面内 1 基序号（用于 `layer -s N`）。"""
    raw = _raw(layer)
    gp = raw.GetPage()
    want = raw.GetName()
    n = _n_layers(op, gp)
    for i in range(1, n + 1):
        try:
            if _raw(gp[i - 1]).GetName() == want:
                return i
        except Exception:
            pass
    raise RuntimeError("找不到图层 %r 的序号" % want)


def _prep(op, layer, name: str = ""):
    # name 保留只为兼容既有调用点，函数体并不使用它。
    """所有 draw 前的固定动作。

    `draw -img` 在错误的活动窗口/图层上会插到别处（实测插到别的图层），
    所以每次都必须显式指定窗口与图层序号。
    """
    raw = _raw(layer)
    gp = raw.GetPage()
    op.lt_exec("win -a %s;" % gp.GetName())
    # 用**图层名**而不是序号：`layer -s <n>` 在不同版本的序号基准不同
    # （0 基/1 基），而名字是稳定的。找到名字后 `layer -s` 让 Origin 自己
    # 解析，可同时兼容两种基准。
    nm = raw.GetName()
    try:
        n = _n_layers(op, gp)
    except Exception:
        n = 1
    for i in range(1, n + 1):
        if op.lt_exec("layer -s %d;" % i):
            try:
                if _raw(gp[i - 1]).GetName() == nm:
                    return
            except Exception:
                pass
    # 兜底：直接用 1 基序号（多数版本 page 图层从 1 开始）
    try:
        op.lt_exec("layer -s %d;" % (raw.GetIndex() + 1))
    except Exception:
        pass


def dline(op, layer, name, x1, y1, x2, y2, color=(0, 0, 0),
          width_pt=1.0, dash=0, transparency=0, arrow=None):
    """画一条线（坐标 = 图层内的坐标，与图层轴刻度同单位）。

    **已知坑**：多个 `-` 选项拼在一条 `set` 命令里时，`-w`（线宽）
    会让 `-pf`（填充）失效。所以样式必须每条 `set` 一个选项。

    dash: 0 = 实线；>0 = Origin 内置虚线样式 N。
          **不能**用 `-ldf` 自定义节拍（实测无效），只能用内置 `-d N`，
          且节拍的**绝对长度随线宽线性变化**，换线宽必须重查节拍表。
    arrow: None / 'end' / 'both'。箭头用 `-a` 的 LabTalk 形式。
    """
    _prep(op, layer, name)
    cmd = ('draw -n %s -l {%g,%g,%g,%g}' % (name, x1, y1, x2, y2))
    if dash:
        cmd += " -d %d" % int(dash)
    op.lt_exec(cmd + ";")
    o = find_obj(layer, name)
    if o is None:
        raise RuntimeError("draw 失败：%s" % name)
    # 颜色/线宽用 LabTalk 对象属性写。高层 `o.color = ...` 是**静默无效**的
    # （实测不报错但画面不变），必须写 `<name>.color = color(r,g,b)`。
    op.lt_exec("%s.color = color(%d,%d,%d); %s.width = %g;"
               % (name, color[0], color[1], color[2], name, width_pt))
    if transparency:
        op.lt_exec("%s.transparency = %d;" % (name, int(transparency)))
    if arrow:
        op.lt_exec("set %s -a %d;" % (name, 2 if arrow == "both" else 1))
    return o


def hline(op, layer, name, y, color=(0, 0, 0), width_pt=1.0, dash=0):
    """横贯整个图层的水平线（x 用图层坐标轴范围）。"""
    x0, x1 = _axis_range(layer, "x")
    return dline(op, layer, name, x0, y, x1, y, color, width_pt, dash)


def vline(op, layer, name, x, color=(0, 0, 0), width_pt=1.0, dash=0):
    y0, y1 = _axis_range(layer, "y")
    return dline(op, layer, name, x, y0, x, y1, color, width_pt, dash)


def _axis_range(layer, axis):
    try:
        lim = layer.xlim if axis == "x" else layer.ylim
        return float(lim[0]), float(lim[1])
    except Exception:
        return (0.0, 1.0)


def rect(op, layer, name, cx, cy, dx, dy, color=(200, 200, 200),
         transparency=0, border=0, border_color=None, border_pt=1.0):
    """矩形。**注意 z 序**：后建的 rect 在下面，晚建的 plot 会盖住它。

    所以"色带/底色块"要用 fill plot，不要用 rect —— rect 永远在曲线之上，
    会挡住数据（这是 R3/Q3 都踩过的坑）。
    """
    _prep(op, layer, name)
    # `-r {x0,y0,x1,y1}` 在本版**无效**（返回 False、无对象）。矩形要用
    # `draw -b` 建出裸框再用 PutX/PutY/PutDX/PutDY 定位，且与图片一样
    # 以**中心**为准。
    op.lt_exec("draw -n %s -b;" % name)
    o = find_obj(layer, name)
    if o is None:
        raise RuntimeError("draw rect 失败：%s" % name)
    o.PutX(float(cx))
    o.PutY(float(cy))
    o.PutDX(float(dx))
    o.PutDY(float(dy))
    op.lt_exec("%s.fillcolor = color(%d,%d,%d);" % (name, color[0], color[1], color[2]))
    if transparency:
        op.lt_exec("%s.transparency = %d;" % (name, int(transparency)))
    op.lt_exec("%s.border = %d;" % (name, 1 if border else 0))
    if border and border_color:
        op.lt_exec("%s.linecolor = color(%d,%d,%d);%s.linewidth = %g;"
                   % (name, border_color[0], border_color[1], border_color[2],
                      name, border_pt))
    return o


def dimage(op, layer, name, path, x, y, dx, dy):
    """插入图片对象。

    X/Y 是**中心**、DX/DY 是尺寸，单位都是**图层坐标轴的刻度单位**
    （不是英寸、不是页面%）。落位有 ~1px 的整数台阶，无法更精细。
    非 ASCII 路径可用；RGBA 透明可用。
    """
    # 路径必须是**盘符开头的 Windows 绝对路径**：`draw -img` 对 MSYS 风格
    # 的 `/tmp/x.png` 会返回 False 且不建对象（实测），而同一文件用
    # `D:\...\x.png` 就正常。这里主动转成绝对路径并统一反斜杠。
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    winpath = path.replace("/", "\\")
    _prep(op, layer, name)
    before = set(obj_names(layer))
    r = op.lt_exec('draw -img "%s";' % winpath)
    if not r:
        raise RuntimeError("draw -img 返回 False：%s" % winpath)
    # `%Z` 在本版**取不回新对象名**（实测恒为空串），所以改用"数量差集"定位。
    # 不能直接用名字查：Origin 自动起的名字（Img1 之类）不可预测。
    o = None
    for cand in set(obj_names(layer)) - before:
        o = find_obj(layer, cand)
        break
    if o is None:
        raise RuntimeError("draw -img 后找不到新对象（%s）" % path)
    o.PutX(float(x))
    o.PutY(float(y))
    o.PutDX(float(dx))
    o.PutDY(float(dy))
    # 统一改成调用方给的名字，便于后续检索/inventory
    _set_name(o, name)
    return o


# ==========================================================================
# 文字
# ==========================================================================

def suppress_axis_ticks(op, axes: str = "xy") -> dict:
    """关掉原生刻度线，返回每根轴"关之前有几根"。

    实测结论（2026b，`probe_ticks.py` 逐条验过）：

        layer.x.tickdir / ticklength / tickstyle / tickstyle / minorticks  → 全 noop
        layer.x.ticks = 1        → 会多出一排朝内的刻度（语义不明，别用）
        layer.x.majorticks = 0   → **真的把刻度关掉**（只剩轴框线）
        layer.x.majorticks = N   → 刻度条数变成 N

    所以"换方向"这件事没法靠属性做，唯一可靠的路是：**关掉原生刻度，自己画**
    （`draw_ticks`）。这也解释了为什么以前所有案例的刻度都朝外——
    从来没控制过，一直是 Origin 默认值。
    """
    seen = {}
    for a in axes:
        # 读回来可能是 NaN（实测 2026b 上 `majorticks` 只写不读），
        # 所以这里只做"尽力记录"，不把读取当成前置条件。
        n = op.lt_float("layer.%s.majorticks" % a)
        seen[a] = None if (n is None or n != n) else int(n)
        op.lt_exec("layer.%s.majorticks = 0;" % a)
    return seen


_FONT_OK = [None]


def ensure_font(op, env) -> str:
    """确认本次会话里"Times New Roman"真的解析成 env.json 记的那个 font id。

    为什么要查：`lab.set_int("font", 473)` 在 id 失效时**不报错**，Origin 会
    静默回落到默认字体（通常是 Arial）。图上只是"字看起来不太一样"，
    MAD 也就差一点点，很容易一路通过验收。

    判定：`font("<family>")` 读回必须等于 env 里的 id。
    返回 family 名字，失败直接 SystemExit（宁可停，也不要出一张字体错的图）。
    """
    if _FONT_OK[0] is not None:
        return _FONT_OK[0]
    fam = (env.d.get("font") or {}).get("family") or "Times New Roman"
    got = op.lt_float('font("%s")' % fam)
    if got is None or got != env.font_id or got in (0.0, -1.0):
        raise SystemExit(
            "字体校验失败：env.json 记录 %r = id %s，但本机 Origin 解析成 %r。\n"
            "后果：所有文字会静默回落成默认字体（图上只是'看着不太一样'）。\n"
            "解决：重跑 calibrate.py 重新标定字体 id。"
            % (fam, env.font_id, got))
    _FONT_OK[0] = fam
    return fam


def ensure_frame_edges(op, layer, ax, page_px, frame_px, edges: dict,
                       width_px: float = 8.0, env=None, color=(0, 0, 0),
                       prefix: str = "fr"):
    """按量测结果补齐缺失的轴框边（Origin 只画它自己那套，缺哪边补哪边）。

    `frame_px` = (left, top, right, bottom) 页面像素。
    **只能补，不能删**：Origin 画出来的轴线关不掉（`showaxes=0` 无效，
    见 known-limits 3.2），所以参考图是左下 L 形轴时无法靠本函数还原。
    """
    left, top, right, bottom = frame_px
    w_pt = float(width_px) / ((env.dpi / 72.0) if env is not None else 8.3333)
    made = []

    def line(name, x1, y1, x2, y2):
        p1 = _page_px_to_ovl(ax, page_px, x1, y1)
        p2 = _page_px_to_ovl(ax, page_px, x2, y2)
        made.append(dline(op, layer, name, p1[0], p1[1], p2[0], p2[1],
                          color=color, width_pt=w_pt))

    if edges.get("top"):
        line(prefix + "_top", left, top, right, top)
    if edges.get("right"):
        line(prefix + "_right", right, top, right, bottom)
    if edges.get("bottom"):
        line(prefix + "_bottom", left, bottom, right, bottom)
    if edges.get("left"):
        line(prefix + "_left", left, top, left, bottom)
    return made


def _page_px_to_ovl(ax, page_px, px: float, py: float):
    """页面像素 → 覆盖层图层的坐标（覆盖层被扩到页面外，直接拿 % 会偏）。"""
    pct_x = px / float(page_px[0]) * 100.0
    pct_y = py / float(page_px[1]) * 100.0
    fx, fy = ax.page_to_frac(pct_x, pct_y)
    return ax.frac_to_data(fx, fy)


def draw_ticks(op, layer, ax, page_px, axis: str, frame_px: tuple,
               positions_px, length_px: float, direction: str = "in",
               width_px: float = 5.0, env=None, color=(0, 0, 0),
               prefix: str = "tk", start_offset_px: float = 0.0):
    """按量测值自绘刻度线。

    `axis`        : 'y'（左边框，刻度沿水平方向）或 'x'（下边框，沿垂直方向）
    `frame_px`    : (x0, y0) 该轴的帧线位置：y 轴给左边框的 x，x 轴给下边框的 y
    `positions_px`: 刻度在另一方向上的位置（y 轴给每根的 y，x 轴给每根的 x）
    `direction`   : 'in' 朝内 / 'out' 朝外
    `width_px`    : 刻度线粗细（像素），会按 env.dpi 换成 pt

    长度与粗细都从参考图量出来（`solve_ticks.py`），这里不写任何常数。

    `start_offset_px`：刻度起点相对帧线的偏移。profile 里的面板矩形取的是
    轴框**外沿**，而参考图里量到的刻度从轴框**内沿**开始，两者差一个轴框厚度
    （实测 6 px）。不传这个偏移，画出来的刻度会短 6 px——第一次 A/B 就是 32 vs 37。
    传 `solve_ticks` 输出里的 `spine_px` 即可。
    """
    if direction not in ("in", "out"):
        raise ValueError("direction 只支持 in / out（both 请画两遍）")
    w_pt = None
    if env is not None:
        w_pt = float(width_px) / (env.dpi / 72.0)
    else:
        w_pt = float(width_px) / 8.3333          # 600dpi 的兜底换算

    made = []
    for i, pos in enumerate(positions_px):
        if axis == "y":
            x0 = float(frame_px[0])
            if direction == "in":
                x0 += start_offset_px
                x1 = x0 + length_px
            else:
                x1 = x0 - length_px
            p1 = _page_px_to_ovl(ax, page_px, x0, pos)
            p2 = _page_px_to_ovl(ax, page_px, x1, pos)
        else:
            y0 = float(frame_px[0])
            if direction == "in":
                y0 -= start_offset_px
                y1 = y0 - length_px
            else:
                y1 = y0 + length_px
            p1 = _page_px_to_ovl(ax, page_px, pos, y0)
            p2 = _page_px_to_ovl(ax, page_px, pos, y1)
        made.append(dline(op, layer, "%s_%s%d" % (prefix, axis, i),
                          p1[0], p1[1], p2[0], p2[1],
                          color=color, width_pt=w_pt))
    return made


def draw_tick_labels(op, layer, ax, blocks, values, fs_pt, env,
                     page_px, prefix="tk", halign="right", bold=False):
    """按 `solve_axis_range --json` 给出的刻度块 bbox，把刻度数字画回去。

    ## 为什么要这个函数

    `delete_auto_titles()` 会连带把 `layer.x/y.showlabels` 关掉（它是给
    "刻度也全部手绘"的场景用的）。手绘刻度的问题是：**坐标从哪来？**
    以前是 build 脚本里手抄 16 个数字（easy 案例就是这么写的），
    换一张图就要重新抄一遍，抄错一个就是整列偏移。

    `solve_axis_range` 本来就要为反解轴范围而去定位这些块，
    顺手把 bbox 也输出（`axis.json` 的 `blocks`），这个函数直接消费它。
    这样"反解范围"和"放置刻度"用的是**同一批实测块**，不可能对不上。

    ## 参数

    `blocks`  : `axis.json` 里 `x`/`y`/`y2` 的 `blocks`，顺序为
                y/y2 自上而下、x 自左向右（与 solve 的输出一致）。
    `values`  : 与 `blocks` **同序**的字符串列表，由调用方给出（人读的）。
    `halign`  : `right`（y 左轴，数字右对齐到轴左边）、
                `center`（x 轴）、`left`（y2 右轴，数字左对齐到轴右边）。

    ## 对齐修正

    `dtext` 的锚点是**墨迹左上角**，而块 bbox 是参考图里那串数字的外框。
    若参考里的数字是右对齐的，直接用 `left` 当锚点会让 "0" 跑到
    左边缘（因为 "0" 比 "100" 窄得多）。
      - right ：用 `block.right - 本串宽` 反推左缘
      - center：用 `block.cx - 本串宽/2`
      - left  ：直接用 `block.left`
    本串宽度用 `figkit` 的字宽模型估（与 dtext 内部同一套），
    所以换算自洽。
    """
    out = []
    for k, (b, v) in enumerate(zip(blocks, values)):
        txt = str(v)
        w = K.ink(txt, fs_pt, env, bold=bold).w
        if halign == "right":
            x = b["right"] - w
        elif halign == "center":
            x = b["cx"] - w / 2.0
        else:
            x = b["left"]
        # 纵向：块 bbox 顶端是墨迹顶，dtext 也按墨迹顶放，直接用
        y = b["top"]
        made = dtext(op, layer, ax, "%s%d" % (prefix, k), txt,
                     (int(round(x)), int(round(y))), fs_pt, env,
                     bold=bold, page_px=page_px)
        out.append((txt, made[0] if made else None))
    return out


def dtext(op, layer, ax, name, text, target_ink_px, fs_pt, env,
          bold=False, color=(0, 0, 0), page_px=(1, 1), rotate=0,
          outline_px=0, outline_color=(255, 255, 255)):
    """按**墨迹左上角**（页面像素）放置文字，返回 (对象, 实际名字)。

    `ax` 是文字所在图层的 `figkit.Axes`；`target_ink_px` 是页面像素坐标。
    所有换算走 `figkit.anchor_for_ink`，build 脚本不应自己算。

    outline_px > 0 时，先在周围 8 个方向画白色副本再画正文。
    因为 Text 是"后建在上"，所以必须**先白后彩**（顺序反了就只剩白字）。
    """
    if rotate not in (0, 90, 270):
        raise ValueError("只支持 0/90/270（Origin 的 rotate 用整数度）")
    ensure_font(op, env)          # 字体不对就停，不要出一张"看起来差不多"的图
    body = K.rich_text(text, [bold] * len(text.split("\n"))) if bold else text
    made = []
    if outline_px > 0:
        for dx, dy in ((-1, -1), (0, -1), (1, -1), (-1, 0),
                       (1, 0), (-1, 1), (0, 1), (1, 1)):
            made.append(_one_text(
                layer, "%s_ol%d%d" % (name, dx + 1, dy + 1), body,
                ax, (target_ink_px[0] + dx * outline_px,
                     target_ink_px[1] + dy * outline_px),
                fs_pt, env, page_px, rotate, outline_color, bold=bold,
                plain=text))
    main = _one_text(layer, name, body, ax, target_ink_px, fs_pt, env,
                     page_px, rotate, color, bold=bold, plain=text)
    made.append(main)
    return made


def _one_text(layer, name, body, ax, target_ink_px, fs_pt, env,
              page_px, rotate, color, bold=False, plain=None):
    # **必须把 bold 传下去**：粗体的墨迹残差与常规不同（实测 +4.5 vs +1.5 px），
    # 漏传会让粗体文字整体偏 3~4 px。这里是踩过的坑，别"优化"掉。
    # **必须用未加标记的纯文本**算锚点：`body` 里带 `\B(...)` 富文本标记，
    # 拿它去量 PIL 墨迹会把这些字符也算进去（宽度暴涨、ox 完全错位，
    # 实测粗体 dx 偏 +3~+5px）。
    lx, ly = K.anchor_for_ink(plain if plain is not None else body, fs_pt, env,
                              target_ink_px, bold=bold, layer=ax,
                              page_px=page_px, rotate=rotate)
    lab = layer.add_label(body, lx, ly)
    lab.set_int("font", env.font_id)
    lab.set_int("fsize", int(round(fs_pt)))
    if rotate:
        lab.set_int("rotate", int(rotate))
    try:
        lab.color = color
    except Exception:
        pass
    _set_name(lab, name)
    return lab


def make_bare(op, layer, margin: float = 3.0):
    """把图层变成"干净画布"：无框、无轴、无图例、无自动标题。

    这是**唯一可靠**的去框方式。实测这些写法都**关不掉轴线**：

        layer.x.show = 0          -> 仍有 130k 黑像素
        layer.x.showaxes = 0      -> 同上
        layer.x.ticks = 0         -> 同上
        layer.x.axis = 0          -> 同上
        layer.frame/box/border = 0 -> 空操作

    唯一有效的是把图层扩到页面之外，让轴线落到画布外。另外图例
    （`Legend`）默认存在且 `remove()` **无效**，必须用 `Legend.show = 0`。

    **用途只有两个，别混用**（盲测踩过，见 known-limits）：

    (a) 纯覆盖层：整页只放文字/线条/图片，不画数据。此时把坐标范围
        强制成 0..1 是**必须的**，因为覆盖层的 x/y 就是页面比例。
    (b) 底图：导出空页做背景，量测用。

    **不要**拿它处理"要放数据的面板图层"。它会把 `layer.x/y.type` 强制
    改成 1 并把范围设成 0..1，于是：
      - 你的 `logy=True` 被覆盖，y 轴变回线性（盲测实测）
      - 你设的 xlim/ylim 被覆盖，数据被挤到画布外
    面板图层应该用 `set_axis(..., logy=True)` 单独设置，不要经过这里。

    返回 `figkit.Axes`（图层矩形），后续所有页面坐标换算都基于它。
    """
    ax = K.overlay_axes(margin)
    op.lt_exec("layer.left=%g;layer.top=%g;layer.width=%g;layer.height=%g;"
               % (ax.left, ax.top, ax.width, ax.height))
    op.lt_exec("layer.x.type=1;layer.x.from=0;layer.x.to=1;"
               "layer.y.type=1;layer.y.from=0;layer.y.to=1;")
    # 这些仍然写一遍：它们不解决问题，但能减少残留元素（刻度标签等）
    op.lt_exec("layer.x.show=0;layer.y.show=0;"
               "layer.x.showaxes=0;layer.y.showaxes=0;"
               "layer.x.ticks=0;layer.y.ticks=0;")
    op.lt_exec("Legend.show=0;")
    delete_auto_titles(op, layer)
    return ax


def ensure_clean(op, layer, max_dark_px: int = 200, margin: float = 3.0):
    """导出后自检"页面是否真的干净"，不干净就报错。

    这条自检救过整轮调试：没有它的时候，轴框一直悄悄留在画面上，
    后面每项量测都被污染（轴粗量成 31px、填充框量成整页）。
    构建脚本必须在导出第一张底图后立刻调它。
    """
    gp = _raw(layer).GetPage()
    a = E.shot(gp, os.path.join(_TMPDIR, "_cleanchk.png"), 1200)
    n = int((a.max(axis=2) < 60).sum())
    if n > max_dark_px:
        raise RuntimeError(
            "页面不干净：%d 个黑像素（阈值 %d）。"
            "通常是图层没扩到页面外，或图例没关。" % (n, max_dark_px))
    return n


def delete_auto_titles(op, layer):
    """删掉 Origin 自动生成的轴标题对象（XB/XT/YL/YR）。

    这些对象会一直画（即使是空字符串也占位），且自动 XB 标题在 PNG 导出时
    不渲染，导致"屏幕上没有、导出后有"的错觉。构建期一律删掉，标题自绘。
    """
    # 注意：`find_obj` 靠遍历 `GetName()`，而自动标题对象在 `set_axis`
    # 之后**才会**被创建。所以这个函数必须在设完轴之后再调一次，
    # 设轴之前调等于没调（盲测实测：make_bare 里调过一次，但之后
    # set_axis 又生成了 4 个新的，导出图里轴标题 "X"/"Y" 全在）。
    # **不能用 `GraphObject.Remove()`** —— 本版 `GraphObject` 根本没有这个
    # 方法，`hasattr` 为 False。原实现套了 try/except 把 AttributeError
    # 吞掉，于是"删了 0 个"却静默返回，导出图里轴标题一直在（盲测实测）。
    # 唯一有效写法是 LabTalk `label -r <名字>`。
    gone = []
    _prep(op, layer)                     # label -r 也是"对当前图层生效"
    # **刻度标签不是图对象，`label -r` 删不掉**，必须用这两个属性关。
    # 实测（6x4in @600dpi 空图，非白像素）：
    #   基线                              17776
    #   layer.x.label.show=0 / tlabel=0   17776（空操作）
    #   layer.x.showlabels=0              16381  ← 有效
    #   x.showlabels + y.showlabels       13230  ← 两者都关
    # 自绘刻度数字时**必须**关掉，否则导出图里会同时有两套数字，
    # 表现为"每个刻度旁多出一个 0"（盲测实测，MAD 从 6.07 一路被拉高）。
    for ax in ("x", "y"):
        if op.lt_exec("layer.%s.showlabels=0;" % ax):
            gone.append("%s.showlabels" % ax)
    for nm in ("XB", "XT", "YL", "YR"):
        for _ in range(3):               # 有些情况下会叠两层同名对象
            if nm not in obj_names(layer):
                break
            if op.lt_exec("label -r %s;" % nm):
                gone.append(nm)
            else:
                break
    return gone


# ==========================================================================
# 数据与绘图
# ==========================================================================

def add_plot(layer, sheet, colx, coly, kind="y", name=None):
    """加一条曲线。

    kind: 'y' = 线或线+符号；'s' = 纯符号；'c' = 柱（column）。

    **`'c'` 不是 `'b'`**。originpro 的 `_plot_type` 只认
    `l/s/y/c/contour` 五个短名 + 长名 `line/scatter/linesymbol/column/contour`，
    传 `'b'` 会直接 `KeyError: 'b'`。早期文档写的是 `'b' = 柱`，
    照着写必然崩——已修正。

    柱状还有一个坑：**柱宽不可控**（原生没有暴露 gap/width 属性），
    要精确控制宽度请用 `add_bar_series`（阶梯数据 + 填充）。
    注意：**纯 Line 加了 -k 符号也不显示**，必须用 'y' 或 's'。

    `sheet` 必须是**工作表对象**（`wb[0]`），**不能是字符串表名**。
    传字符串时 `add_plot` 静默返回 None（不抛异常、不报错），
    后面的 `p.get_str("name")` 才崩，报错信息完全指不到真正原因。
    这是盲测里实际踩到的坑（见 known-limits）。
    """
    if isinstance(sheet, str):
        raise TypeError(
            "add_plot 的 sheet 必须是工作表对象，不能是字符串 %r。"
            "用法：ws = wb[0]; add_plot(layer, ws, 'time', 'rate')" % sheet)

    # **列名不要用 "X" / "A" 这类单字母保留名**。
    # 实测（P8 双轴图）：列名叫 ("X","A") 时 add_plot 本身正常，但**一旦
    # 调用 set_axis 设范围，曲线会被重新绑定成 y=x**——Y 轴标题退回成
    # "X"，曲线画在 (0,0)-(10,10) 上，与真实数据无关。
    # 同样数据换成 ("t","v") 就完全正常。这是纯静默失败：没有任何报错。
    #
    # 判据来自 `qa_compare` 的"Y 轴标题"和"曲线墨迹行"两项对不上。
    _RESERVED = {"x", "y", "a", "b", "c", "d"}
    for _c in (colx, coly):
        if isinstance(_c, str) and _c.strip().lower() in _RESERVED:
            import warnings
            warnings.warn(
                "add_plot 的列名 %r 是 Origin 保留的单字母名。"
                "**设轴范围后曲线可能被重新绑定**（静默失败，不报错）。"
                "请改用 'time'/'rate' 这类明确的名字。" % _c,
                RuntimeWarning, stacklevel=2)
    p = layer.add_plot(sheet, coly=coly, colx=colx, type=kind)
    if p is None:
        raise RuntimeError(
            "add_plot 返回 None：通常是列名不存在。"
            "先确认 ws.get_labels('L') 里有 %r 和 %r" % (colx, coly))
    # 数据图**不是**图对象（不出现在 GraphObjects 里），名字由 Origin 生成，
    # 形如 `<工作簿名>_<列短名>`（实测 "D_B"）。给 add_plot 传 name= 是
    # **无效**的：`set <你起的名字>` 会静默失败，样式全不生效。
    # 所以这里把真实名字记到对象上并打印，构建脚本必须用它。
    real = p.get_str("name")
    if name:
        try:
            p._figkit_alias = name
        except Exception:
            pass
        if real != name:
            print("   [prims] 数据图真实名字是 %r（不是 %r），"
                  "样式请用 set %s ..." % (real, name, real))
    return p


def set_style(op, plot, color=None, lw=None, dash=0, symbol=None, size=None,
              fill=None, fill_to=None, fill_color=None, fill_alpha=0,
              layer=None):
    """一次性设置曲线样式。参数为 None 的项不写。

    集中在一处的原因：`-csf`/`-cse`/`-csfr`/`-cser` 四个"填色"写法里
    **只有 -cse 有效**（实测），而 `-pfv` 的语义还带次序依赖。散落在
    各处写必然出错。
    """
    # **必须先激活目标图层**。`set <数据图名> ...` 是"对当前图层的当前
    # 绘图生效"，图层不是活动图层时整条命令返回 False 且**不报错**。
    # 盲测里 set_style 少了这一步，6 条曲线的样式全部静默丢失（导出图里
    # 是 6 条粗黑块）。这是本文件最贵的一个教训。
    # **图层必须显式传入**（或从 plot 上取得到）。同一张工作表被加到多个
    # 图层时，Origin 给每条曲线的 `name` 是**同一个**（都是 `Book1_A`），
    # 名字不再唯一。`set Book1_A ...` 只对**当前图层**里的那条生效，其余
    # 静默不动。盲测里 6 条曲线全叫 Book1_A，只有面板 1 那两条上了色，
    # 面板 2/3 的曲线根本没画出来（因为 `-w 1.6` 没生效 = 宽度 0）。
    lay = layer if layer is not None else getattr(plot, "layer", None)
    if lay is not None:
        _prep(op, lay)

    # **`layer -s N` 必须和 `set` 写在同一条命令里**。
    # 分成两次 `lt_exec` 时，中间 Origin 会把活动图层切走，`set` 落到别处，
    # 而且返回 True。实测（两条同名曲线分别要绿色/蓝色）：
    #   `layer -s 1;` 然后 `set Book1_A -c color(...)`  -> 绿 1477 / 蓝 0
    #   `layer -s 1; set Book1_A -c color(...)` 一条    -> 绿 1477 / 蓝 652
    # 也就是说分成两条时只有**当前活动层**那条生效，另一条静默丢弃。
    # 名字也不唯一（同一张表的同名列加到不同图层，名字都是 `Book1_A`），
    # 所以只能靠"先激活再 set，且同一批命令"来定位。
    pre = ""
    if lay is not None:
        try:
            pre = "layer -s %d;" % (_layer_index(op, lay))
        except Exception:
            pre = ""

    nm = plot.get_str("name")
    cmds = []
    if color is not None:
        cmds.append("-c color(%d,%d,%d)" % tuple(color))
    if lw is not None:
        # **`-wp` 才是线宽，`-w` 不是**。实测（1200px 宽导出，量中间一列
        # 的连续像素段）：`-w 1/3/6/10/13` 全部得到 1 px，`-wp 10` 得到 32 px。
        # 原始代码写的 `-w %.2f` 一直没生效，只是恰好没报错。
        cmds.append("-wp %.2f" % lw)
    if dash:
        cmds.append("-d %d" % int(dash))
    if symbol is not None:
        cmds.append("-k %d" % int(symbol))
    if size is not None:
        cmds.append("-z %.2f" % size)
    if fill:
        cmds.append("-pf 1")
        if fill_to is not None:
            cmds.append("-pfv %d" % int(fill_to))
        if fill_color is not None:
            cmds.append("-pfb color(%d,%d,%d)" % tuple(fill_color))
        if fill_alpha:
            cmds.append("-pfa %d" % int(fill_alpha))
    # **每个选项单独一条 `set`**，不能拼成一条。
    # 实测：把 `-w` 和 `-pf` 拼在同一条 `set` 里时，填充整体失效
    # （填充像素 978068 -> 580，只剩一条细线），且不报错。
    # 拆成多条后全部生效。
    # **不要**在这里写 `set %s -wp 0`。`-wp` 是线宽，`-wp 0` 等于把线宽
    # 设成 0，曲线只剩 1 px（实测）。原代码本意是"关掉连线只留符号"，
    # 但那是 `-w`（见 capability-matrix：`-w` 是连线开关，会让 `-pf` 失效）。
    # 现在两项都由调用方通过 lw= / symbol= 显式给，这里不做任何预设。
    bad = []
    for c in cmds:
        if not op.lt_exec(pre + "set %s %s;" % (nm, c)):
            bad.append(c)
    if bad:
        # 静默失败是本项目最主要的 bug 来源，这里直接喊出来。
        raise RuntimeError(
            "set_style 有 %d 个选项没生效：%s\n"
            "最常见原因：目标图层不是活动图层（已由 _prep 处理），"
            "或选项语法不支持。曲线名 %r" % (len(bad), bad, nm))
    return plot


def set_axis(op, layer, xlim=None, ylim=None, logx=False, logy=False,
             left=None, top=None, width=None, height=None):
    """设置图层矩形与坐标轴范围（一次写全，避免中间态被渲染）。

    **log 轴的 from/to 用真实值，但必须分两步写**。实测：

        layer.y.type=1; layer.y.from=100; layer.y.to=1000;

    写完读回来变成 `from=78.0, to=60.0` —— Origin 把 `from/to` 当**指数**
    解释（log10(100)=2 之类的位置换算），于是轴范围变成 10^78 .. 10^60，
    整条数据落到画布外，图上什么都没有。这就是盲测里"log 轴无效"的真因，
    不是 type 没生效（type 一直是 1）。

    正确顺序是**先设 type，单独一条命令，再设 from/to**：

        layer.y.type=1;
        layer.y.from=100; layer.y.to=1000;

    这样 from/to 才按真实数据值解释。
    """
    # **必须激活目标图层**。`layer.x.from=...` 是"对当前图层生效"，图层
    # 不是活动图层时命令返回 True 但改的是**别的图层**（盲测实测：读回来
    # 是 from=78.0 to=60.0，看着像"被当成指数解释"，其实是改了另一个层）。
    # 下面这三种写法在"图层已激活"时结果完全一致（实测绿像素都是 8767），
    # 所以真正的坑不在写法，在激活 —— 别去调命令顺序，先修这一步。
    _prep(op, layer)
    if left is not None:
        op.lt_exec("layer.left=%g;layer.top=%g;layer.width=%g;layer.height=%g;"
                   % (left, top, width, height))
    # 关于 `from/to` 读回鬼值（78.0 / 60.0 / 32.0）的**已证伪假设**：
    #
    #   曾以为"type 和 from/to 混在一条命令里会被当成指数解释"，
    #   实测证伪：图层激活后，下面三种写法结果**完全一致**
    #   （导出图绿像素都是 8767）：
    #       layer.y.type=1; 然后 layer.y.from/to   （分两条）
    #       layer.y.from/to 然后 layer.y.type=1     （顺序反转）
    #       layer.y.type=1;layer.y.from/to          （一条命令）
    #   真因是**图层没激活**：不激活时命令返回 True，但改的是当前活动
    #   图层（另一个面板），于是本图层读回旧值，看着像"鬼值"。
    #   修法是在函数开头 `_prep(op, layer)`。
    #
    # **仍然成立的要求**：必须放在所有 `add_plot` 之后。`add_plot` 会把轴
    # 重置成默认 0..10（不是数据范围，别指望它自动适配），在它之前设的
    # 范围会被冲掉。
    if xlim:
        op.lt_exec("layer.x.type=%d;" % (1 if logx else 0))
        op.lt_exec("layer.x.from=%g;layer.x.to=%g;" % (xlim[0], xlim[1]))
    if ylim:
        op.lt_exec("layer.y.type=%d;" % (1 if logy else 0))
        op.lt_exec("layer.y.from=%g;layer.y.to=%g;" % (ylim[0], ylim[1]))

    return layer


def fix_log_range(op, layer, xlim=None, ylim=None):
    """兜底：画完所有曲线后强制把轴范围钉回去（含 log）。

    用在"必须先 set_axis 才能加 plot，但 add_plot 又重置了范围"的场合。
    做法是先把 type 切成线性再切回目标类型，强制刷新解释方式，
    最后写 from/to。比反复调 set_axis 可靠。
    """
    for axis, lim, islog in (("x", xlim, False), ("y", ylim, True)):
        if not lim:
            continue
        op.lt_exec("layer.%s.type=0;" % axis)
        op.lt_exec("layer.%s.from=%g;layer.%s.to=%g;"
                   % (axis, lim[0], axis, lim[1]))
        if islog:
            op.lt_exec("layer.%s.type=1;" % axis)
    return layer

# ==========================================================================
# 背景色带：必须用"另一张图层"
# ==========================================================================

def add_band_plots(op, gp, band_layer_idx, sheet, colx, coly, color,
                   to_base=True):
    """在指定图层上把 sheet[coly] 填到轴底，形成一条背景色带。

    **为什么要单独占一个图层**（盲测结论，含一次已证伪的误判）：

    曾经认为"同一图层内 fill plot 永远画在曲线之上"，**这是错的**。
    同层先 fill 后曲线时，曲线红色像素 2527 px，完全可见
    （`selftest_prims.curve_on_top` 就是断言这条）。当时看到"曲线像素极少"
    的真因是 `-w` 没生效（`set` 落到别的图层），线宽≈0。

    真正成立的是另一条：**图层 z 序 = 创建顺序，后建的在上并完全遮住
    先建的**。两层各画一条同位置曲线：先建那条 13 px、后建那条 420 px。

    所以在**多面板**场景下，如果每个面板都要一层色带 + 一层数据，
    必须让色带层先建，否则同位置的数据层会互相遮挡。
    单面板不必拆层。

    用法：
        lay_band = gp.add_layer()          # 后加的层
        add_band_plot(o, gp, 2, ws, "X", "TOP", (215,218,205))
        # 曲线用 gp[0]（layer 1）

    注意：两个图层必须设**相同的**矩形与轴范围，否则色带与曲线错位。
    """
    lay = gp[band_layer_idx - 1]
    _prep(op, lay)
    p = add_plot(lay, sheet, colx, coly, kind="y")
    nm = p.get_str("name")
    opts = ["-pf 1"]
    if to_base:
        opts.append("-pfv 0")
    opts.append("-pfb color(%d,%d,%d)" % tuple(color))
    opts.append("-pfa 100")
    bad = [c for c in opts if not op.lt_exec("set %s %s;" % (nm, c))]
    if bad:
        raise RuntimeError("色带选项失败 %s（曲线名 %r）" % (bad, nm))
    # 色带自身不描边、不加符号，否则会画出一条可见的边界线
    op.lt_exec("set %s -wp 0.1;" % nm)   # 线宽 0.1（`-wp` 才是线宽）
    op.lt_exec("set %s -k 0;" % nm)
    return p


def mirror_axes(op, gp, src_idx, dst_idx, xlim, ylim, logx=False, logy=False):
    """把 src 图层的矩形与轴范围复制到 dst，保证两层完全对齐。

    色带层与数据层**必须**范围一致，否则色带边界落在错误的 y 上。
    """
    _prep(op, gp[src_idx - 1])
    geom = {}
    for k in ("left", "top", "width", "height"):
        geom[k] = op.lt_float("layer.%s" % k)
    _prep(op, gp[dst_idx - 1])
    op.lt_exec("layer.left=%g;layer.top=%g;layer.width=%g;layer.height=%g;"
               % (geom["left"], geom["top"], geom["width"], geom["height"]))
    set_axis(op, gp[dst_idx - 1], xlim=xlim, ylim=ylim, logx=logx, logy=logy)
    return geom



# ==========================================================================
# 误差棒（误差棒原生不存在，用线段画）
# ==========================================================================

def add_errorbar_segments(op, layer, x, y, err=None, err_lo=None,
                          err_hi=None, cap_frac=0.32, color=(0, 0, 0),
                          lw=1.0, name="errbar", zorder_last=True):
    """把误差棒画成一组**线段**（竖线 + 上下横帽）。

    ## 为什么不用原生的

    实测：Origin 2026b 的 Python/LabTalk 侧**没有可用的误差棒开关**。
    两轮探针共 25 个候选，全部无效：

    | 候选 | 结果 |
    |---|---|
    | `set %C -eb 1` / `-eb 3` | exec=False（语法不认） |
    | `layer.plot1.errorbar.show=1` | exec=False |
    | `layer.plot1.eb=1` | exec=False |
    | `layer -eb 1` | exec=True，像素零变化 |
    | `plotxy iy:=(1,2) plot:=201` | exec=False |
    | `wks.col3.type=N`（N=0..7，建图**前**设） | 全 16 组零变化 |
    | `wks.col3.axis=N`（N=0..7，建图**前**设） | 全 16 组零变化 |

    也就是说 `add_plot` 只认两列，列的 plot designation 不会让它自动
    长出误差棒。既然如此，就用**线段**画——误差棒的视觉本质就是线段，
    而且这样每一根都能精确控制，不依赖版本。

    ## 参数

    `x`, `y`      : 数据点（列表或数组）
    `err`         : 对称误差；或分别给 `err_lo` / `err_hi`（可为 None）
    `cap_frac`    : 横帽**总宽**，单位是相邻 x 间距的比例（0.34 = 帽宽占
                    间距的 34%，即 ±17%）。**是总宽不是半宽**——
                    与 matplotlib `capsize` / 参考图量测的口径一致。
                    早期版本按半宽实现，导致帽宽整整翻倍（P10 实测：
                    436px vs 参考 215px，qa_compare 报"复刻墨 94% / 参考 47%"）。
    `name`        : 只是打印用，真实数据图名由 Origin 生成

    ## 断开方式

    每根线段之间插一个 `nan`。Origin 遇到缺失值会把线断开，
    这是把"一堆线段"画成"互不相连"的标准做法。

    返回 (plot 对象, 真实名)。
    """
    import math
    xs = list(x)
    ys = list(y)
    n = len(xs)
    if n == 0:
        raise ValueError("add_errorbar_segments: x 为空")
    if err_lo is None:
        err_lo = err
    if err_hi is None:
        err_hi = err
    if err_lo is None or err_hi is None:
        raise ValueError("err 与 err_lo/err_hi 至少要给一组")

    # 相邻 x 间距的中位数 -> 帽半宽（数据单位）
    diffs = [abs(xs[i + 1] - xs[i]) for i in range(n - 1)]
    step = float(np.median(diffs)) if diffs else 1.0
    cap = step * float(cap_frac) / 2.0      # 总宽 -> 半宽

    nan = float("nan")
    bx, by = [], []
    for i in range(n):
        lo = float(err_lo[i]) if not isinstance(err_lo, (int, float)) else float(err_lo)
        hi = float(err_hi[i]) if not isinstance(err_hi, (int, float)) else float(err_hi)
        y0, y1 = ys[i] - lo, ys[i] + hi
        # 竖线
        bx += [xs[i], xs[i], nan]
        by += [y0, y1, nan]
        # 上帽
        bx += [xs[i] - cap, xs[i] + cap, nan]
        by += [y1, y1, nan]
        # 下帽
        bx += [xs[i] - cap, xs[i] + cap, nan]
        by += [y0, y0, nan]

    wb = op.new_book()
    ws = wb[0]
    ws.from_list(0, bx, lname="ebx")
    ws.from_list(1, by, lname="eby")
    op.lt_exec("win -a %s; wks.col1.axis=4;wks.col2.axis=1;" % wb.name)
    p = add_plot(layer, ws, "ebx", "eby", kind="y")
    # 线宽用 -wp（`-w` 是连线开关，见附录 A10）；不加符号
    set_style(op, p, color=color, lw=lw, layer=layer, symbol=0)
    return p, p.get_str("name")


# ==========================================================================
# 柱状（原生柱状宽度不可控，用阶梯数据 + 填充画）
# ==========================================================================

def add_bar_series(op, layer, x, heights, width_frac=0.8,
                   color=(0, 0, 0), fill_color=(200, 200, 200), lw=0.8,
                   baseline=0.0):
    """画一组宽度**精确可控**的柱子，返回 (plot, 真实名)。

    ## 为什么不用原生 `kind='c'`

    原生柱状（`add_plot(kind='c')`）能用，但**柱宽完全不可控**。
    实测（Origin 2026b，4x3in @600dpi，5 根柱，x 间距 400px）：

    | 写法 | 结果 |
    |---|---|
    | 默认 | 柱宽 254px（占间距 63.5%） |
    | `set %C -bw 40/50/60/80/100` | exec=True，**像素零变化** |
    | `set %C -bw 30` | **柱子整根消失**（破坏性） |
    | `set %C -g 10/30/50` | **柱子整根消失**（破坏性） |
    | `set %C -g 70` | 无变化 |
    | `plot1.gap=` / `layer.plot1.gap=` | exec=False（语法不认） |
    | theme 访问器 `p.get_float(k)` 穷举 40 个键 | 只有 `color` / `line.width` / `symbol.size` / `transparency` 四个键存在，**没有任何 gap/width 键** |

    也就是说：**柱宽这个属性在当前环境根本没有暴露出来**。
    而柱宽是柱状图最容易"一眼看出不对"的参数，不能凑合。

    ## 做法

    阶梯数据 + 填充。每根柱写成闭合矩形 `(c-w/2,0) (c-w/2,h) (c+w/2,h)
    (c+w/2,0)`，柱与柱之间插 `nan` 断开，再把这条线**填充到 baseline**。
    填充方向用 `-pfv 0`（填到轴底），这是已验证有效的原语。

    代价：产物在 Origin 里是一条"填充曲线"而不是"柱状图"，
    在 Origin UI 里不能直接改 gap 滑块。换来的是宽度精确可控、
    并可复现。对"按参考图复刻"这个目标，可控性更重要。
    """
    xs = list(x)
    hs = list(heights)
    n = len(xs)
    if n == 0:
        raise ValueError("add_bar_series: x 为空")
    if n > 1:
        gaps = [abs(xs[i + 1] - xs[i]) for i in range(n - 1)]
        step = float(np.median(gaps))
    else:
        step = 1.0
    half = step * float(width_frac) / 2.0

    nan = float("nan")
    bx, by = [], []
    for c, h in zip(xs, hs):
        x0, x1 = c - half, c + half
        bx += [x0, x0, x1, x1, nan]
        by += [baseline, h, h, baseline, nan]

    wb = op.new_book()
    ws = wb[0]
    ws.from_list(0, bx, lname="barx")
    ws.from_list(1, by, lname="barh")
    op.lt_exec("win -a %s; wks.col1.axis=4;wks.col2.axis=1;" % wb.name)
    p = add_plot(layer, ws, "barx", "barh", kind="y")
    set_style(op, p, color=color, lw=lw, layer=layer, symbol=0,
              fill=True, fill_to=0, fill_color=fill_color)
    return p, p.get_str("name")
