# -*- coding: utf-8 -*-
"""把另一组逐帧序列（如火焰高度 H）合并进 series.json。

用法（face 环境）:
    python merge_series.py series.json --csv H.csv --prefix H_ --name H
    python merge_series.py series.json --json extra.json --name H

CSV 需含 minute 列及 <prefix><列名> 各列（如 H_L1...H_L4）。
JSON 需为 {"H": [[...L1...],[...L2...],...]} 或 {"H": {"L1":[...], ...}}。
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("series")
ap.add_argument("--csv")
ap.add_argument("--prefix", default="")
ap.add_argument("--json")
ap.add_argument("--name", required=True)
ap.add_argument("--out")
a = ap.parse_args()

p = Path(a.series)
d = json.loads(p.read_text(encoding="utf-8"))
cols = d["columns"]
n = d.get("nframes", 0)
d.setdefault("series", {})

if a.csv:
    rows = {int(r["minute"]): r for r in csv.DictReader(open(a.csv, encoding="utf-8-sig"))}
    arr = []
    for c in cols:
        key = a.prefix + c
        if a.prefix + c not in next(iter(rows.values())):
            raise KeyError("CSV 缺列 " + key)
        arr.append([float(rows[m][key]) for m in range(n)])
    d["series"][a.name] = arr
elif a.json:
    ex = json.loads(Path(a.json).read_text(encoding="utf-8"))
    v = ex[a.name] if a.name in ex else ex
    if isinstance(v, dict):
        d["series"][a.name] = [v[c] for c in cols]
    else:
        d["series"][a.name] = v
else:
    raise SystemExit("需要 --csv 或 --json")

out = Path(a.out) if a.out else p
out.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
print("wrote", out, "series keys", list(d["series"]), "rows", len(d["series"][a.name]))
