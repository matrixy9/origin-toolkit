# -*- coding: utf-8 -*-
"""通用 Origin 逐帧渲染：改工作表数据 → 导出 PNG 帧。

运行于 **origin 环境**（只有 originpro，无 numpy / 无 PIL）。

配置字段（完整例子见 assets/config_cable.json）：
{
  "opju": "源 .opju", "work_copy": "临时副本 .opju", "graph": "Graph2",
  "frames_dir": "输出帧目录", "series_out": "输出序列 JSON",
  "width": 1500, "nframes": 125,
  "label_order": ["L1","L2","L3","L4"],
  "curves": [ {"book":"Book1", "cols":[1,3,5,7], "labels":["L4","L3","L2","L1"]} ],
  "trails": [ {"book":"SphereMarkers", "step":5, "cursor":true,
               "groups":[{"x":0,"y":1,"z":2,"curve":0}] } ],
  "guides": [ {"book":"PeakGuides",
               "groups":[{"cols":[0,1,2],"reveal":79}] } ],
  "texts": [ {"name":"Text", "layer":1, "reveal":79} ],
  "restore_final": true, "test_frames": [0,31,79,124]
}

列号全部是 **0 基**；reveal 为"从第几帧起显示"，省略时尝试从文本内容里的 (NN) 解析。
隐藏一条辅助线必须把该组 cols 全部写 0（只写 Y 列无效）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

import originpro as op

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import session as S                                            # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--config", required=True)
ap.add_argument("--test", action="store_true", help="只渲染 test_frames 指定的几帧")
ap.add_argument("--no-verify", action="store_true",
                help="关闭逐帧回读校验（不推荐；默认开着，能立刻发现截断静默失败）")
a = ap.parse_args()
cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
if a.no_verify:
    VERIFY = False

for k in ("opju", "work_copy", "frames_dir", "series_out"):
    cfg[k] = os.path.abspath(cfg[k])
if os.path.exists(cfg["work_copy"]):
    try:
        os.remove(cfg["work_copy"])
    except PermissionError:
        # 上一次崩溃留下的 Origin 还占着这个副本。别人的机器上更常见：
        # Origin 崩溃/被强杀后不会释放 .opju 句柄。
        print("  副本被占用，先清理残留 Origin 进程…", flush=True)
        S.kill_origin(quiet=True, wait=8.0)
        os.remove(cfg["work_copy"])
shutil.copy2(cfg["opju"], cfg["work_copy"])
Path(cfg["frames_dir"]).mkdir(parents=True, exist_ok=True)

op.set_show(False)
op.open(cfg["work_copy"])
# **异常路径也要收尾**：脚本中途抛错时如果不 op.exit()，下一个进程
# 会连到僵尸实例、或像上面那样连文件都删不掉。atexit 是覆盖面最广的兜底。
import atexit
atexit.register(lambda: S.exit(op))
gp = op.find_graph(cfg["graph"])
op.lt_exec(f"win -a {cfg['graph']};")

N = int(cfg["nframes"])
W = int(cfg.get("width", 1500))


def wc(sheet, col, vals):
    try:
        sheet.from_list(col, [float(x) for x in vals])
    except (TypeError, ValueError) as e:
        raise SystemExit(
            "写列失败：源列里已经有非数值单元格（Origin 的 missing 显示为 '--'）。"
            "先用原始数据重存一份 .opju，或把这些行补成数值。原始错误：%r" % e)


def sheet_of(book):
    ws = op.find_sheet("w", book)
    if ws is None:
        raise RuntimeError("找不到工作表 %s（用 probe_opju.py 查真实短名）" % book)
    return ws


# ---- 曲线 ----
CURVES = []
for grp in cfg.get("curves", []):
    ws = sheet_of(grp["book"])
    labels = grp.get("labels", [])
    for i, c in enumerate(grp["cols"]):
        v = ws.to_list(c)
        if len(v) < N:
            raise RuntimeError("列 %s!%d 只有 %d 行，少于 nframes=%d" % (grp["book"], c, len(v), N))
        CURVES.append({"ws": ws, "col": c, "label": labels[i] if i < len(labels) else str(c),
                       "vals": v[:N]})
print("curves", [(c["label"], c["col"], len(c["vals"])) for c in CURVES], flush=True)

# ---- 标记点轨迹 ----
TRAILS = []
for tr in cfg.get("trails", []):
    ws = sheet_of(tr["book"])
    for g in tr["groups"]:
        orig = {k: ws.to_list(g[k]) for k in g if k in ("x", "y", "z")}
        TRAILS.append({"ws": ws, "g": g, "orig": orig,
                       "step": int(tr.get("step", 5)),
                       "cursor": bool(tr.get("cursor", True))})

# ---- 辅助线 ----
GUIDES = []
for gd in cfg.get("guides", []):
    ws = sheet_of(gd["book"])
    for g in gd["groups"]:
        GUIDES.append({"ws": ws, "cols": g["cols"],
                       "orig": [ws.to_list(c) for c in g["cols"]],
                       "reveal": float(g.get("reveal", 0))})

# ---- 文本对象 ----
TEXTS = []
for t in cfg.get("texts", []):
    li = gp[int(t.get("layer", 1)) - 1]
    o = li.obj.GraphObjects(t["name"])
    txt = o.GetStrProp("text")
    rev = t.get("reveal")
    if rev is None:
        m = re.search(r"\((\d+(?:\.\d+)?)\)", txt or "")
        rev = float(m.group(1)) if m else 0.0
    TEXTS.append({"obj": o, "text": txt, "reveal": float(rev)})
print("trails", len(TRAILS), "guides", len(GUIDES), "texts",
      [(t["text"], t["reveal"]) for t in TEXTS], flush=True)


VERIFY = True          # 每帧回读一次，验证截断真的生效（--no-verify 可关）


def _check_trail(tr, m):
    """轨迹回读：x 列里非 missing 的个数应当等于"已到期的定点数 +（可选）1 枚游标"。"""
    g = tr["g"]
    k = min(m // tr["step"] + 1, len(tr["orig"].get("x", [])))
    want = k + (1 if tr["cursor"] else 0)
    vals = S.read_col(tr["ws"], g["x"])
    got = sum(1 for v in vals if not S.is_missing(v))
    if got != want:
        raise RuntimeError(
            "第 %d 帧标记点写入不对：工作表 %s 第 %d 列应有 %d 个点，实际 %d。"
            % (m, g.get("book", "?"), g["x"], want, got))


def _check_guide(gd, m):
    """引线回读：隐藏时应全为 0，显示时应等于原始值。

    为什么单独查这个：隐藏一条辅助线必须把**整组列**写 0（只写 Y 列无效，
    线仍会留在图上）。回读能立刻发现"只写了一半"的情况。
    """
    on = m >= gd["reveal"]
    col = gd["cols"][0]
    vals = S.read_col(gd["ws"], col)
    if on:
        ref = gd["orig"][0]
        bad = sum(1 for a, b in zip(ref, vals)
                  if not S.is_missing(b) and abs(float(b) - float(a)) > 1e-9)
        if bad:
            raise RuntimeError("第 %d 帧引线未还原：%d 个值与原始不一致" % (m, bad))
    else:
        nonzero = sum(1 for v in vals
                      if not S.is_missing(v) and abs(float(v)) > 1e-12)
        if nonzero:
            raise RuntimeError(
                "第 %d 帧引线没隐藏：列 %d 还有 %d 个非零值（整组都要写 0）"
                % (m, col, nonzero))


def _check_curve(c, m):
    """回读校验：第 m 行之后应当全是 missing。

    为什么值得每帧花一次读取：`col(2)[40:125]=0` 这类写法**不报错也不生效**，
    一旦本机/本版本行为变了，整批帧会在中途悄悄变成"曲线不生长"，
    而肉眼要看到第 60 帧才发现。回读一次约 1 ms，比返工便宜得多。
    """
    miss = S.count_missing(c["ws"], c["col"])
    want = max(0, len(c["vals"]) - (m + 1))
    if miss < want:
        raise RuntimeError(
            "第 %d 帧截断没生效：列 %s 应有 %d 个 missing，实际 %d。"
            "先跑 probe_truths.py 确认 T1 是否仍成立。" % (m, c["label"], want, miss))


def draw(m):
    # 1) 曲线：m 之后写 NaN → Origin 显示 missing，折线干净断开
    for c in CURVES:
        v = c["vals"]
        wc(c["ws"], c["col"], [x if i <= m else float("nan") for i, x in enumerate(v)])
        if VERIFY:
            _check_curve(c, m)

    # 2) 轨迹：已到期的定点 + 当前游标点，其余 NaN
    for t in TRAILS:
        g, orig = t["g"], t["orig"]
        ox, oy = orig.get("x", []), orig.get("y", [])
        k = m // t["step"] + 1
        k = min(k, len(ox))
        tx = list(ox[:k])
        ty = list(oy[:k])
        if t["cursor"]:
            ci = int(g.get("curve", 0))
            tx.append(float(m))
            ty.append(float(CURVES[ci]["vals"][m]))
        pad = [float("nan")] * (len(ox) - len(tx))
        wc(t["ws"], g["x"], tx + pad)
        wc(t["ws"], g["y"], ty + pad)
        if "z" in g:
            wc(t["ws"], g["z"], list(orig["z"]))

    # 3) 辅助线：整组写 0 才隐藏
    for gd in GUIDES:
        on = m >= gd["reveal"]
        for c, v in zip(gd["cols"], gd["orig"]):
            wc(gd["ws"], c, list(v) if on else [0.0] * len(v))

    # 4) 静态文本
    for t in TEXTS:
        t["obj"].SetText(t["text"] if m >= t["reveal"] else "")

    if VERIFY:
        for tr in TRAILS:
            _check_trail(tr, m)
        for gd in GUIDES:
            _check_guide(gd, m)

    p = os.path.join(cfg["frames_dir"], "f%03d.png" % m)
    gp.save_fig(p, type="png", replace=True, width=W)
    return p


def restore():
    for c in CURVES:
        wc(c["ws"], c["col"], c["vals"])
    for t in TRAILS:
        for k, v in t["orig"].items():
            wc(t["ws"], t["g"][k], list(v))
    for gd in GUIDES:
        for c, v in zip(gd["cols"], gd["orig"]):
            wc(gd["ws"], c, list(v))
    for t in TEXTS:
        t["obj"].SetText(t["text"])


# ---- 输出序列（按 label_order 重排）----
order = cfg.get("label_order") or [c["label"] for c in CURVES]
by_label = {c["label"]: c["vals"] for c in CURVES}
if all(lb in by_label for lb in order):
    series = {"A": [by_label[lb] for lb in order]}
    Path(cfg["series_out"]).write_text(
        json.dumps({"columns": order, "nframes": N, "series": series}, ensure_ascii=False),
        encoding="utf-8")
    print("series_out", cfg["series_out"], flush=True)
else:
    print("警告：label_order 与曲线 labels 不匹配，跳过 series_out", flush=True)

if a.test:
    for m in cfg.get("test_frames", [0, 31, 79, 124]):
        draw(m)
        print("test frame", m, flush=True)
else:
    t0 = time.time()
    for m in range(N):
        draw(m)
        if m % 25 == 0:
            print("frame", m, round(time.time() - t0, 1), "s", flush=True)
    if cfg.get("restore_final", True):
        restore()
    print("render done", round(time.time() - t0, 1), "s", flush=True)

op.exit()
