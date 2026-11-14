# -*- coding: utf-8 -*-
"""探测一个 .opju 的结构，输出 JSON 供编写动画配置使用。

用法（origin 环境）:
    python probe_opju.py <file.opju> --out probe.json
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import originpro as op

ap = argparse.ArgumentParser()
ap.add_argument("opju")
ap.add_argument("--out", default="probe.json")
ap.add_argument("--head", type=int, default=4, help="每列开头读几个值")
a = ap.parse_args()

op.set_show(False)
op.open(os.path.abspath(a.opju))
out: dict = {"file": a.opju, "pages": [], "books": {}, "graphs": {}}
try:
    for kind, tag in (("w", "workbook"), ("g", "graph")):
        try:
            for pb in op.pages(kind):
                out["pages"].append({"kind": tag, "name": pb.name, "long_name": pb.lname})
        except Exception as e:
            out["pages"].append({"kind": tag, "error": repr(e)})

    for item in out["pages"]:
        if item.get("kind") != "workbook":
            continue
        name = item["name"]
        d = {"shape": None, "cols": []}
        out["books"][name] = d
        ws = op.find_sheet("w", name)
        if ws is None:
            d["error"] = "find_sheet returned None"
            continue
        nr, nc = ws.shape
        d["shape"] = [nr, nc]
        for j in range(nc):
            c = {"index": j}
            # **参数顺序是 (col, type)**，不是 (type, col)。
            # 继承来的版本写成 get_label(tag, j)，每次都抛 ValueError 并被兜成 "?"，
            # 于是"所有列都没有 long name"——看起来像工程的问题，其实是探针写错了。
            for tag, key in (("L", "long_name"), ("U", "unit"), ("C", "comment")):
                try:
                    c[key] = ws.get_label(j, tag)
                except Exception:
                    c[key] = "?"
            try:
                vals = ws.to_list(j)
                c["len"] = len(vals)
                c["head"] = vals[: a.head]
                c["max"] = max(vals) if vals and all(isinstance(x, (int, float)) for x in vals) else None
                if c["max"] is not None:
                    c["argmax"] = vals.index(c["max"])
            except Exception as e:
                c["error"] = repr(e)
            d["cols"].append(c)

    for item in out["pages"]:
        if item.get("kind") != "graph":
            continue
        name = item["name"]
        g = {"layers": {}}
        out["graphs"][name] = g
        op.lt_exec(f"win -a {name};")
        try:
            for ax in ("xb", "yl"):
                g[ax] = op.get_lt_str(ax + ".text")
        except Exception as e:
            g["axis_err"] = repr(e)
        gp = op.find_graph(name)
        for i in range(len(gp)):
            op.lt_exec(f"page.active = {i + 1};")
            li = gp[i]
            L = {"plots": [], "objects": []}
            g["layers"][str(i + 1)] = L
            try:
                for p in li.plot_list():
                    L["plots"].append(p.name)
            except Exception as e:
                L["plot_err"] = repr(e)
            op.lt_exec('obj$ = "";')
            op.lt_exec('doc -e G { obj$ = obj$ + "%B" + "|"; };')
            names = [x for x in op.get_lt_str("obj").split("|") if x]
            for nm in names:
                try:
                    o = li.obj.GraphObjects(nm)
                    rec = {"name": nm, "type": o.GetNumProp("type"),
                           "x": round(o.GetNumProp("x1"), 4),
                           "y": round(o.GetNumProp("y1"), 4)}
                    try:
                        rec["text"] = o.GetStrProp("text")
                    except Exception:
                        rec["text"] = None
                    L["objects"].append(rec)
                except Exception as e:
                    L["objects"].append({"name": nm, "error": repr(e)})
finally:
    op.exit()

p = Path(a.out).resolve()
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print("wrote", p)
print("books:", {k: v.get("shape") for k, v in out["books"].items()})
for gn, g in out["graphs"].items():
    for li, L in g["layers"].items():
        print(gn, "layer", li, "plots", len(L["plots"]), "objects", len(L["objects"]))
