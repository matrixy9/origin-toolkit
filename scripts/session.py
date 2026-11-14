# -*- coding: utf-8 -*-
"""session —— Origin 会话生命周期（**只依赖标准库 + originpro**）。

为什么单独抽出来
----------------
复刻与动画两条工作流都要做同一件事：杀掉僵尸进程 → 在**副本**上开文件 →
让目标窗口成为活动窗口 → 干完活 → `op.exit()`。这段逻辑以前散在 `envlib.py`
里，而 `envlib` 顶部 import 了 numpy / Pillow——在"Origin 环境只有 originpro"
的机器上（动画工作流的来源机器就是这种配置）根本 import 不进来。

所以本模块的硬约束：
  * 允许 `import originpro`
  * **禁止** import numpy / PIL / pandas
这样它能在任何有 Origin 的 Python 里跑；需要数组的模块再自己 import。

另外两条来自实测的规矩写在这里，避免每个脚本各写一遍：
  * 进程名是 `Origin64.exe`（不是 `Origin.exe`）
  * 不调用 `op.exit()` 会残留进程，下一次 `op.open()` 可能直接挂起（无输出）
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ORIGIN_EXE = "Origin64.exe"
# 杀进程后等待时间：实测 <5 s 时新的 op.new()/op.open() 仍有概率连到旧实例，
# 表现为"改了没生效"。8 s 是动画工作流给的实测值，这里沿用。
KILL_WAIT_S = 8.0


def kill_origin(quiet: bool = True, wait: float = KILL_WAIT_S) -> None:
    """清掉僵尸 Origin。不清理会连到旧实例，导致"改了没生效"的假象。"""
    try:
        subprocess.run(["taskkill", "/F", "/IM", ORIGIN_EXE],
                       capture_output=True, timeout=30)
    except Exception as e:                                     # pragma: no cover
        if not quiet:
            print("  !! taskkill:", e)
    time.sleep(min(wait, 1.5) if quiet else wait)


def start(show: bool = False):
    """拉起 Origin 并返回 originpro 模块（不清进程，由调用方决定）。"""
    import originpro as op
    op.set_show(show)
    return op


def boot(show: bool = False, kill: bool = True, wait: float = KILL_WAIT_S):
    """一条龙：杀进程 → 起 Origin。返回 originpro 模块。"""
    if kill:
        kill_origin(quiet=True, wait=wait)
    return start(show=show)


def open_copy(op, src: str, dst: str, graph: str | None = None):
    """在**副本**上打开，返回 (graph_page 或 None)。

    永远不直接打开源文件：逐帧渲染会把工作表写花，动画跑完还得能还原，
    源文件被改坏一次就找不回原始数据了。
    """
    src, dst = os.path.abspath(src), os.path.abspath(dst)
    if not os.path.isfile(src):
        raise SystemExit("找不到 opju：%s" % src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        os.remove(dst)
    shutil.copy2(src, dst)
    op.open(dst)
    if graph is None:
        return None
    gp = op.find_graph(graph)
    if gp is None:
        raise SystemExit("打开 %s 后找不到图 %r（用 opju_probe.py 查真实名字）" % (dst, graph))
    activate(op, graph)
    return gp


def activate(op, graph: str) -> None:
    """让图窗口成为活动窗口。

    必须做：`doc -e G` 在活动窗口是工作簿时返回 0 个对象，
    保存前不激活甚至会清空文本对象。
    """
    op.lt_exec("win -a %s;" % graph)


def exit(op, quiet: bool = True) -> None:
    """关闭 Origin。失败也要吞掉——收尾阶段再抛异常会盖住真正的问题。"""
    try:
        op.exit()
    except Exception as e:                                     # pragma: no cover
        if not quiet:
            print("  !! op.exit():", e)


class Session:
    """`with Session(graph="Graph2") as (op, gp):` 形式，异常时也能收尾。"""

    def __init__(self, src: str | None = None, work_copy: str | None = None,
                 graph: str | None = None, show: bool = False, kill: bool = True):
        self.src, self.work_copy, self.graph = src, work_copy, graph
        self.show, self.kill = show, kill
        self.op = None
        self.gp = None

    def __enter__(self):
        self.op = boot(show=self.show, kill=self.kill)
        if self.src:
            self.gp = open_copy(self.op, self.src, self.work_copy, self.graph)
        return self.op, self.gp

    def __exit__(self, *exc):
        exit(self.op)
        return False


# --------------------------------------------------------------------------
# 写数据 + 回读校验
# --------------------------------------------------------------------------

def read_col(ws, col: int) -> list:
    """整列读回。`to_list` **必须传列号**，不带参数会报错。"""
    return list(ws.to_list(col))


def write_col_checked(op, ws, col: int, values, tol: float = 1e-9) -> tuple:
    """写整列并回读校验，返回 (写入数, 不一致数)。

    为什么必须回读：`col(2)[40:125]=0`、`range rr=[Book1]1!2; rr[40:125]=0`
    这类 LabTalk 写法**不报错也不生效**（实测单元格完全不变）。
    "lt_exec 返回 True" 不能当作成功的证据，只有回读可以。

    NaN 写入后回读是字符串 `'--'`，按 missing 处理，不算不一致。
    """
    vals = [float("nan") if v is None else v for v in values]
    ws.from_list(col, vals)
    back = read_col(ws, col)
    bad = 0
    for a, b in zip(vals, back[:len(vals)]):
        if a != a:                                            # NaN
            if str(b).strip() not in ("--", "nan", ""):
                bad += 1
            continue
        try:
            if abs(float(b) - float(a)) > tol:
                bad += 1
        except (TypeError, ValueError):
            bad += 1
    return len(vals), bad


MISSING_LIKE = {"--", "nan", "none", ""}


def is_missing(v) -> bool:
    """判一个回读值是不是 missing。

    **必须同时认字符串 `'--'` 和 float `nan`**：实测 Origin 2026b 的
    `to_list()` 把 missing 读成 float nan，2024 读成 `'--'`（见
    references/origin-truths.md T1）。只认其中一种就会得出"截断失败"的假结论——
    第一版 `count_missing` 就是这么误报的。
    """
    if isinstance(v, float) and v != v:
        return True
    return str(v).strip().lower() in MISSING_LIKE


def count_missing(ws, col: int) -> int:
    """回读整列里 missing 的个数，用于验证截断真的生效了。"""
    return sum(1 for v in read_col(ws, col) if is_missing(v))
