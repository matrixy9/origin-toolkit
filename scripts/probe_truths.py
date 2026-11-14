# -*- coding: utf-8 -*-
"""probe_truths —— 现场测 Origin 的行为，不靠版本号猜。

为什么要有这个脚本
------------------
两条并行工作流各自踩过一批坑：一条说"写 NaN 是唯一可靠的截断方式"，
另一条说"save_fig 只认 width"。这些结论分别来自 Origin 2024 和 2026b。
**把结论按版本号写进文档是错的**——换一个小版本就可能变。正确做法是：

    每到一个新机器 / 新 Origin 版本，跑一遍本脚本，把实测值写进
    `references/origin-truths.md`，代码再按探测结果决定走哪条路。

判定原则：**看回读，不看返回值**。LabTalk 的 `lt_exec()` 返回 True 不等于语句生效。

用法
----
    python probe_truths.py                  # 跑全部，打印
    python probe_truths.py --json truths.json
    python probe_truths.py --markdown       # 输出可直接贴进文档的表格

只依赖标准库 + originpro；PNG 尺寸用 IHDR 解析，不 import PIL。
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import session as S                                            # noqa: E402

RESULTS = []
MISSING_LIKE = {"--", "nan", "none", ""}


def rec(tid, claim, observed, verdict, note=""):
    RESULTS.append({"id": tid, "claim": claim, "observed": observed,
                    "verdict": verdict, "note": note})
    mark = {"confirmed": "✔ 成立", "refuted": "✘ 不成立", "unknown": "? 未测"}[verdict]
    print("  %-4s %s\n       观测：%s" % (tid, mark, observed), flush=True)


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("不是 PNG: %s" % path)
    return struct.unpack(">II", head[16:24])


def is_missing(v):
    return str(v).strip().lower() in MISSING_LIKE


def activate_book(op, ws):
    """让工作表所在的书成为活动窗口。

    **踩过的坑**：`win -a <sheet 名>` 静默无效——Origin 的窗口名是书（Book1），
    不是表（Sheet1）。对工作簿操作前必须激活书，否则 `cell()`、`wks.nrows`
    这类 LabTalk 语句全部落在别的窗口上，表现为"改了没生效"。
    """
    book = ws.get_book()
    book.activate()
    op.lt_exec("win -a %s;" % book.name)
    return book


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Origin 行为探针（需要 Origin）")
    ap.add_argument("--json", default="", help="把结果写成 JSON")
    ap.add_argument("--markdown", action="store_true", help="额外输出 markdown 表格")
    a = ap.parse_args(argv)

    here = os.path.dirname(os.path.abspath(__file__))
    work = os.path.join(here, "_truths")
    os.makedirs(work, exist_ok=True)

    t0 = time.time()
    print("启动 Origin（会先杀掉残留进程）…", flush=True)
    op = S.boot()
    n = 20
    try:
        ws = op.new_sheet("w", lname="Truths")
        ws.from_list(0, [float(i) for i in range(n)])
        ws.from_list(1, [float(10 + i) for i in range(n)])
        book = activate_book(op, ws)
        print("  工作表 %s / 书 %s / shape=%s" % (ws.name, book.name, ws.shape))

        # ---- T1 from_list 写 NaN → missing ------------------------------
        ws.from_list(1, [float(i) if i <= 9 else float("nan") for i in range(n)])
        back = list(ws.to_list(1))
        miss_rep = repr(back[12])
        rec("T1", "`from_list` 写 NaN → 该点变为 missing（曲线断开、不掉底）",
            "第 12 行回读 = %s（第 5 行 %r）" % (miss_rep, back[5]),
            "confirmed" if is_missing(back[12]) else "refuted",
            "回读可能是 '--' 或 float nan，视版本而定；判 missing 要两种都认")

        # ---- T2 col()[a:b]=0 静默失败 -----------------------------------
        ws.from_list(1, [float(10 + i) for i in range(n)])
        activate_book(op, ws)
        op.lt_exec("col(2)[10:19] = 0;")
        v = list(ws.to_list(1))[12]
        rec("T2", "`col(2)[10:19]=0` 静默失败（不报错、单元格不变）",
            "第 12 行回读 = %r（期望若失效应为 22）" % (v,),
            "confirmed" if abs(float(v) - 22) < 1e-9 else "refuted")

        # ---- T3 range rr[a:b]=0 静默失败 --------------------------------
        ws.from_list(1, [float(10 + i) for i in range(n)])
        activate_book(op, ws)
        op.lt_exec("range rr = [%s]1!2; rr[10:19] = 0;" % book.name)
        v = list(ws.to_list(1))[12]
        rec("T3", "`range rr=[Book]1!2; rr[a:b]=0` 静默失败",
            "第 12 行回读 = %r" % (v,),
            "confirmed" if abs(float(v) - 22) < 1e-9 else "refuted")

        # ---- T4 单格 cell(r,c)=0/0 → missing ----------------------------
        ws.from_list(1, [float(10 + i) for i in range(n)])
        activate_book(op, ws)
        op.lt_exec("cell(13,2) = 0/0;")
        v = list(ws.to_list(1))[12]
        rec("T4", "单格 `cell(r,c)=0/0` 生效，回读为 missing",
            "第 13 行第 2 列回读 = %r" % (v,),
            "confirmed" if is_missing(v) else "refuted",
            "需要先激活书；窗口激活错位时这条会假失败")

        # ---- T5 cell() 返回字符串 ---------------------------------------
        v = ws.cell(0, 1)
        rec("T5", "`ws.cell(r,c)` 返回 str（不是 float）",
            "%r（%s）" % (v, type(v).__name__),
            "confirmed" if isinstance(v, str) else "refuted")

        # ---- T6 wks.nrows 截断所有列 ------------------------------------
        ws.from_list(1, [float(10 + i) for i in range(n)])
        before = ws.shape[0]
        activate_book(op, ws)
        op.lt_exec("wks.nrows = 12;")
        after = ws.shape[0]
        la = len(list(ws.to_list(0)))
        rec("T6", "`wks.nrows=N` 会连所有列一起截断，且不可逆",
            "shape 行数 %d → %d，A 列长度 %d" % (before, after, la),
            "confirmed" if after == 12 and la == 12 else "refuted",
            "逐帧动画不能用它做截断（减掉的行回不来）")

        # ---- T7 文本对象读写 --------------------------------------------
        gp = op.new_graph("TruthsG")
        gl = gp[0]
        gl.add_label("hello \\c1(79)", 0.2, 0.5)
        gp.activate()
        op.lt_exec('obj$ = "";')
        op.lt_exec('doc -e G { obj$ = obj$ + "%B" + "|"; };')
        names = [x for x in op.get_lt_str("obj").split("|") if x]
        txt = txt2 = None
        if names:
            o = gl.obj.GraphObjects(names[0])
            txt = o.GetStrProp("text")
            o.SetText("changed \\c1(31)")
            txt2 = o.GetStrProp("text")
        rec("T7", "`GetStrProp('text')` 可读、`SetText()` 可写（含反斜杠安全）",
            "枚举 %d 个对象；读 %r → 写后 %r" % (len(names), txt, txt2),
            "confirmed" if txt2 == "changed \\c1(31)" else "refuted")

        # ---- T8 set_lt_str 遇反斜杠 -------------------------------------
        probe = "abc\\c1(79)def"
        try:
            op.set_lt_str("tg$", probe)
            got = op.get_lt_str("tg$")
        except Exception as e:
            got = "异常 %r" % e
        rec("T8", "`set_lt_str` 遇到反斜杠会吞引号 / 读回不一致",
            "写入 %r → 读回 %r" % (probe, got),
            "refuted" if got == probe else "confirmed",
            "无论结论如何，改图上的文字一律用 SetText 更稳")

        # ---- T9 save_fig 只认 width -------------------------------------
        gp.activate()
        p1 = os.path.join(work, "t9.png")
        gp.save_fig(p1, type="png", replace=True, width=1200)
        w, h = png_size(p1)
        pw, ph = op.lt_float("page.width"), op.lt_float("page.height")
        ratio = (ph / pw) if pw else 0
        rec("T9", "`save_fig(width=W)` 高度按页面比例决定（无法指定高度）",
            "请求宽 1200 → PNG %dx%d；页面读数 %.0f×%.0f，比例 %.4f，期望高 %.0f"
            % (w, h, pw, ph, ratio, w * ratio),
            "confirmed" if w == 1200 and abs(h - w * ratio) <= 2 else "refuted")

        # ---- T10 doc -e G 与活动窗口 ------------------------------------
        ws2 = op.new_sheet("w", lname="Truths2")
        ws2.from_list(0, [1.0, 2.0, 3.0])
        activate_book(op, ws2)
        op.lt_exec('obj$ = "";')
        op.lt_exec('doc -e G { obj$ = obj$ + "%B" + "|"; };')
        n_inactive = len([x for x in op.get_lt_str("obj").split("|") if x])
        gp.activate()
        op.lt_exec('obj$ = "";')
        op.lt_exec('doc -e G { obj$ = obj$ + "%B" + "|"; };')
        n_active = len([x for x in op.get_lt_str("obj").split("|") if x])
        rec("T10", "枚举图对象前必须 `win -a <Graph>`，否则拿到 0 个",
            "工作簿激活时 %d 个；图激活后 %d 个" % (n_inactive, n_active),
            "confirmed" if n_inactive == 0 and n_active > 0 else "refuted")

        # ---- T11 get_lt_var 不存在 --------------------------------------
        rec("T11", "`op.get_lt_var` 不存在（只有 get_lt_str/set_lt_str/set_lt_var）",
            "hasattr(op,'get_lt_var') = %s" % hasattr(op, "get_lt_var"),
            "refuted" if hasattr(op, "get_lt_var") else "confirmed")

        # ---- T12 中文路径导出 -------------------------------------------
        cn = os.path.join(work, "中文路径_测试.png")
        try:
            gp.activate()
            gp.save_fig(cn, type="png", replace=True, width=400)
            ok_cn = os.path.isfile(cn) and png_size(cn)[0] == 400
        except Exception as e:
            ok_cn = False
            print("      中文路径异常：%r" % e)
        rec("T12", "含中文的路径可以直接用 save_fig 导出",
            "写入 %s → %s" % (os.path.basename(cn), "成功" if ok_cn else "失败"),
            "confirmed" if ok_cn else "refuted",
            "合成阶段写图要用 PIL.Image.save（cv2 对中文路径静默失败）")

        # ---- T13 find_sheet 的参数是书(窗口)名，不是表短名 ---------------
        # 这条正好推翻了另一份笔记里的“必须用短名”——在本机，用**书的 long name**
        # 能找到，用表的短名（Sheet1）返回 None。差别来自“书/表”同名与不同名。
        by_book = op.find_sheet("w", "Truths")
        by_short = op.find_sheet("w", ws.name)
        rec("T13", "`find_sheet('w', X)` 的 X 是书（窗口）名；传表短名返回 None",
            "X=书的 lname 'Truths' → %s；X=表短名 %r → %s"
            % (type(by_book).__name__, ws.name, type(by_short).__name__),
            "confirmed" if by_book is not None and by_short is None else "unknown",
            "旧笔记写“必须用短名”，在本机不成立；建表时把书和表命名成一样才不会踩")

        # ---- T14 `win -a <表名>` 无效，必须激活书 -----------------------
        # 这是本轮排查里最耗时的一条：所有 LabTalk 写操作会“静默落空”，
        # 现象和 T2/T3 一模一样，但原因完全不同。
        ws.from_list(1, [float(10 + i) for i in range(n)])
        op.lt_exec("win -a %s;" % ws.name)        # 故意用表名（错的写法）
        op.lt_exec("cell(6,2) = 0/0;")
        v_bad = list(ws.to_list(1))[5]
        ws.from_list(1, [float(10 + i) for i in range(n)])
        activate_book(op, ws)                       # 正确：先激活书
        op.lt_exec("cell(6,2) = 0/0;")
        v_ok = list(ws.to_list(1))[5]
        rec("T14", "`win -a <表短名>` 不是有效激活；必须先激活书再 `win -a <书名>`",
            "用表名激活后 cell 写入：%r（未生效）；用书名激活后：%r（生效）"
            % (v_bad, v_ok),
            "confirmed" if not is_missing(v_bad) and is_missing(v_ok) else "refuted",
            "“改了没生效”第一嫌疑就是它，而不是 T2/T3")

        try:
            op.save(os.path.join(work, "truths.opju"))
        except Exception as e:
            print("  (保存探针工程失败，不影响结论：%r)" % e)
    finally:
        S.exit(op)

    dt = round(time.time() - t0, 1)
    c = sum(1 for r in RESULTS if r["verdict"] == "confirmed")
    f = sum(1 for r in RESULTS if r["verdict"] == "refuted")
    u = len(RESULTS) - c - f
    print("\n共 %d 条：成立 %d / 不成立 %d / 未测 %d，用时 %.1f s"
          % (len(RESULTS), c, f, u, dt))
    if a.markdown:
        print("\n| ID | 论断 | 实测 | 结论 |\n|---|---|---|---|")
        for r in RESULTS:
            print("| %s | %s | %s | %s |"
                  % (r["id"], r["claim"], r["observed"].replace("|", "\\|"),
                     {"confirmed": "成立", "refuted": "不成立",
                      "unknown": "未测"}[r["verdict"]]))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "seconds": dt, "results": RESULTS},
                      fh, ensure_ascii=False, indent=1)
        print("写入", a.json)
    return 0 if u == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
