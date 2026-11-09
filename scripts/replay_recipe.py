# -*- coding: utf-8 -*-
"""replay_recipe.py —— 配方回放：从一份 recipe.json 重建整个工程并验收。

## 要解决的问题

"复刻一次成功"和"这个方法可复现"是两件事。前者只要有人盯着就能做到；
后者要求：换一台机器、换一个 agent、隔三个月，还能得到同样的结果。

`recipe.json` 就是为此存在的：它把一次成功的复刻压缩成
**输入清单 + 步骤序列 + 预期结果**，让回放变成机械动作。

## recipe.json 的结构

```json
{
  "name": "figQ3",
  "profile": "cases/figQ3/profile.json",
  "inputs": {
    "reference": "refs/REF_Fig_Q3.png",
    "data": ["data/q3.csv"],
    "assets": {"photo_a": "refs/photos/a.png"}
  },
  "env": {"dpi": 600, "origin": "2026b", "originpro": "1.1.15"},
  "steps": [
    {"op": "kill_origin"},
    {"op": "start_origin", "show": false},
    {"op": "set_page", "w_in": 13.238, "h_in": 8.117},
    {"op": "build", "script": "cases/figQ3/build.py"},
    {"op": "export_png", "path": "outputs/q3.png"},
    {"op": "certify", "expect_grade": ["D2", "D1", "D0"]}
  ],
  "expected": "cases/figQ3/expected.json"
}
```

## 两种回放模式

- `--dry-run`：只校验输入齐不齐、步骤能不能解析、预期文件在不在。
  **不启动 Origin**。冷启动测试应该先跑这个。
- 默认：真的执行。

## 为什么步骤要写成声明式而不是直接跑 Python

因为"跑一个脚本"这个动作里藏着所有环境假设（工作目录、解释器、
Origin 状态、清理时机）。把每步写成 `{"op": ...}` 之后，
回放器可以**逐步打印**、可以在失败时停在那一步、可以在没有 Origin
的机器上跳过 Origin 相关的步骤而不整体崩溃。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

LEVELS = ["D3", "D2", "D1", "D0"]

SUPPORTED_OPS = {
    "kill_origin",      # 关掉所有 Origin 进程
    "start_origin",     # 启动 Origin
    "set_page",         # 建一个页并设尺寸
    "build",            # 跑图件自己的 build 脚本
    "export_png",       # 导出 PNG
    "composite",        # 用 PIL 合成（贴缩略图/照片）
    "inspect_ref",      # 重跑参考图量测
    "qa",               # 跑 qa_compare
    "certify",          # 跑 certify
    "assert_file",      # 断言某个文件存在且非空
    "expect",           # 用 expected.json 校验是否相对基线倒退
    "sleep",
}


class StepFail(Exception):
    pass


# ==========================================================================
# 加载与校验
# ==========================================================================

def load_recipe(path):
    with open(path, encoding="utf-8") as f:
        r = json.load(f)
    for k in ("name", "profile", "steps"):
        if k not in r:
            raise StepFail("recipe 缺必填字段 `%s`" % k)
    for i, st in enumerate(r["steps"]):
        if "op" not in st:
            raise StepFail("第 %d 步缺 `op`" % (i + 1))
        if st["op"] not in SUPPORTED_OPS:
            raise StepFail("第 %d 步的 op `%s` 不认识（支持：%s）"
                           % (i + 1, st["op"], ", ".join(sorted(SUPPORTED_OPS))))
    return r


def resolve(base, p):
    """相对路径的解析顺序：recipe 目录 → skill 根目录 → 当前目录。

    为什么要多级回退：recipe 里既有"图件本地的相对路径"（build 脚本、
    产物），也有"技能目录下的公共路径"（profile.json、scorecard.json）。
    只按 recipe 目录解析会让后者全部变成"文件不存在"，
    而报错信息看起来像是产物丢了——排查成本很高。
    """
    if not p:
        return p
    if os.path.isabs(p):
        return p
    cands = [os.path.normpath(os.path.join(base, p)),
             os.path.normpath(os.path.join(os.path.dirname(HERE), p)),
             os.path.normpath(p)]
    for c in cands:
        if os.path.exists(c):
            return c
    return cands[0]                     # 都不存在时返回首选，让报错指出预期位置


def check_inputs(r, base, verbose=True):
    """校验输入齐不齐。**只查存在性，不查内容**——内容由各步骤自己验。"""
    problems = []
    inp = r.get("inputs") or {}
    for key, val in inp.items():
        vals = val if isinstance(val, list) else [val]
        for v in vals:
            if not isinstance(v, str):
                continue
            full = resolve(base, v)
            if not os.path.exists(full):
                problems.append("inputs.%s 找不到：%s" % (key, full))
    for k in ("profile", "expected"):
        if r.get(k):
            full = resolve(base, r[k])
            if not os.path.exists(full):
                problems.append("%s 找不到：%s" % (k, full))
    if verbose:
        for p in problems:
            print("  !! %s" % p)
    return problems


# ==========================================================================
# 执行
# ==========================================================================

class Runner:
    def __init__(self, recipe, base, dry=False, keep_origin=False):
        self.r = recipe
        self.base = base
        self.dry = dry
        self.keep_origin = keep_origin
        self.env = None
        self.op = None
        self.gp = None
        self.artifacts = {}
        self.log = []

    def note(self, msg):
        self.log.append(msg)
        print(msg)

    def run(self):
        steps = self.r["steps"]
        t0 = time.time()
        for i, st in enumerate(steps, start=1):
            op = st["op"]
            desc = st.get("desc") or ""
            print("[%2d/%2d] %-14s %s" % (i, len(steps), op, desc))
            if self.dry and op not in ("assert_file",):
                print("         (dry-run 跳过)")
                continue
            try:
                getattr(self, "op_" + op)(st)
            except StepFail as e:
                print("\n步骤 %d (%s) 失败：%s" % (i, op, e))
                return False, self.log
            except Exception as e:                             # noqa: BLE001
                print("\n步骤 %d (%s) 异常：%r" % (i, op, e))
                return False, self.log
        self.note("全部 %d 步完成，用时 %.1f s" % (len(steps), time.time() - t0))
        return True, self.log

    # ---------------- 各步骤 ----------------

    def op_kill_origin(self, st):
        import envlib as E
        if self.dry:
            print("         (dry-run)")
            return
        E.kill_origin()

    def op_start_origin(self, st):
        if self.dry:
            return
        import envlib as E
        import figkit as K
        self.op = E.start(show=st.get("show", False))
        self.env = K.Env()
        print("         Origin 已启动，env.json 已载入")

    def op_set_page(self, st):
        if self.dry:
            return
        import envlib as E
        w_in = st.get("w_in") or self.r.get("env", {}).get("w_in")
        h_in = st.get("h_in") or self.r.get("env", {}).get("h_in")
        if not (w_in and h_in):
            raise StepFail("set_page 缺 w_in/h_in，且 recipe.env 里也没有")
        self.gp = self.op.new_graph(st.get("name", "Replay"))
        E.set_page(self.op, self.gp, w_in, h_in)
        self.gp.activate()
        print("         页面 %.3f x %.3f in" % (w_in, h_in))

    def op_build(self, st):
        script = resolve(self.base, st["script"])
        if not os.path.isfile(script):
            raise StepFail("build 脚本不存在：%s" % script)
        cwd = os.path.dirname(script)
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run([sys.executable, script], cwd=cwd, env=env,
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        tail = (r.stdout or "").strip().splitlines()[-st.get("tail", 6):]
        for ln in tail:
            print("         | " + ln)
        if r.returncode != 0:
            err = (r.stderr or "").strip().splitlines()[-6:]
            raise StepFail("build 返回 %d\n%s" % (r.returncode, "\n".join(err)))

    def op_export_png(self, st):
        if self.dry:
            return
        import envlib as E
        path = resolve(self.base, st["path"])
        if not self.gp:
            raise StepFail("当前没有活动页，export_png 之前要 start_origin+set_page")
        w_px = st.get("w_px")
        E.shot(self.gp, path, w_px)
        self.artifacts["png"] = path
        print("         -> %s" % path)

    def op_composite(self, st):
        script = resolve(self.base, st["script"])
        if not os.path.isfile(script):
            raise StepFail("composite 脚本不存在：%s" % script)
        self.op_build(dict(st, script=script))

    def op_inspect_ref(self, st):
        ref = resolve(self.base, st["ref"])
        out = resolve(self.base, st["out"])
        self._py([os.path.join(HERE, "inspect_ref.py"), ref, "--out", out])
        self.artifacts["profile_measured"] = out

    def op_qa(self, st):
        prof = resolve(self.base, st.get("profile") or self.r["profile"])
        png = resolve(self.base, st.get("png") or self.artifacts.get("png", ""))
        self._py([os.path.join(HERE, "qa_compare.py"), prof, png])

    def op_certify(self, st):
        prof = resolve(self.base, st.get("profile") or self.r["profile"])
        png = resolve(self.base, st.get("png") or self.artifacts.get("png", ""))
        jout = resolve(self.base, st["json"]) if st.get("json") else ""
        cmd = [os.path.join(HERE, "certify.py"), prof, png]
        if jout:
            cmd += ["--json", jout]
        out = self._py(cmd, check=False)
        # 从 JSON 读等级（不要从 stdout 里抓正则——格式会变）
        grade = None
        if jout and os.path.isfile(jout):
            with open(jout, encoding="utf-8") as f:
                grade = json.load(f).get("grade")
        expect = st.get("expect_grade") or ["D0", "D1", "D2", "D3"]
        print("         等级 %s（期望 %s）" % (grade, "/".join(expect)))
        if grade not in expect:
            raise StepFail("等级 %s 不在期望集 %s 内" % (grade, expect))

    def op_expect(self, st):
        """用 expected.json 校验本次结果，判定是否有**倒退**。

        为什么要有这一步：certify 只回答"这次是多少分"，不回答
        "比上次差了吗"。没有这一步时，一次改动把 MAD 从 1.54 弄到 2.4，
        certify 仍然会给出同样的等级，回放照样"成功"。
        """
        exp_path = resolve(self.base, st.get("expected") or self.r["expected"])
        with open(exp_path, encoding="utf-8") as f:
            exp = json.load(f)
        sc_path = resolve(self.base, st["scorecard"])
        with open(sc_path, encoding="utf-8") as f:
            sc = json.load(f)

        fails, warns = [], []

        # 等级：不得低于 expected.grade
        g = sc.get("grade")
        want = exp.get("grade")
        if want and g:
            if LEVELS.index(g) < LEVELS.index(want):
                fails.append("等级 %s 低于预期 %s" % (g, want))

        c = exp.get("checks") or {}

        # 尺寸
        cv = c.get("canvas") or {}
        if cv.get("w_px"):
            # 从逐项明细里取尺寸行
            got = None
            for row in sc.get("rows", []):
                if row["item"].startswith("页面像素尺寸"):
                    got = row["out"]
                    break
            if got:
                gw, gh = (int(x) for x in got.lower().split("x"))
                tol = cv.get("size_tol_px", 1)
                if abs(gw - cv["w_px"]) > tol or abs(gh - cv["h_px"]) > tol:
                    fails.append("尺寸 %s 超出预期 %dx%d±%d"
                                 % (got, cv["w_px"], cv["h_px"], tol))

        # 全图指标
        mt = c.get("metrics") or {}
        m = sc.get("metrics") or {}
        if mt.get("mad_max") and m.get("mad") is not None:
            if m["mad"] > mt["mad_max"]:
                fails.append("MAD %.2f 超过上限 %.2f"
                             % (m["mad"], mt["mad_max"]))
            elif m["mad"] > mt["mad_max"] * 0.9:
                warns.append("MAD %.2f 逼近上限 %.2f"
                             % (m["mad"], mt["mad_max"]))
        if mt.get("frac_gt40_max") and m.get("frac_gt40") is not None:
            if m["frac_gt40"] > mt["frac_gt40_max"]:
                fails.append(">40 %.2f%% 超过上限 %.2f%%"
                             % (100 * m["frac_gt40"], 100 * mt["frac_gt40_max"]))

        # 计数
        qc = c.get("qa_counts") or {}
        for k, v in qc.items():
            got = (sc.get("counts") or {}).get(k, 0)
            if got > v:
                fails.append("%s 项 %d 超过上限 %d" % (k, got, v))

        for w in warns:
            print("         warn %s" % w)
        if fails:
            for f in fails:
                print("         FAIL %s" % f)
            raise StepFail("expected.json 校验未通过（%d 项）" % len(fails))
        print("         ok 与 expected.json 一致（等级 %s，MAD %.2f）"
              % (g, (m or {}).get("mad", float("nan"))))

    def op_assert_file(self, st):
        p = resolve(self.base, st["path"])
        if not os.path.isfile(p):
            raise StepFail("文件不存在：%s" % p)
        n = os.path.getsize(p)
        if n < st.get("min_bytes", 1):
            raise StepFail("文件太小（%d 字节）：%s" % (n, p))
        print("         ok %s (%d 字节)" % (os.path.basename(p), n))

    def op_sleep(self, st):
        time.sleep(float(st.get("s", 1)))

    def _py(self, args, check=True):
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run([sys.executable] + args, env=env,
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        tail = (r.stdout or "").strip().splitlines()[-8:]
        for ln in tail:
            print("         | " + ln)
        if check and r.returncode != 0:
            raise StepFail("子进程返回 %d：%s" % (r.returncode, " ".join(args)))
        return r.stdout or ""


# ==========================================================================
# 环境预检
# ==========================================================================

def preflight(recipe):
    """检查这台机器能不能跑这份 recipe。**结果要能一眼看懂缺什么。**"""
    out = []
    try:
        import originpro                                        # noqa: F401
        out.append(("originpro", True, "已安装"))
    except Exception as e:                                      # noqa: BLE001
        out.append(("originpro", False, str(e)))
    try:
        import numpy, scipy, PIL                                # noqa: F401
        out.append(("numpy/scipy/PIL", True, "已安装"))
    except Exception as e:                                      # noqa: BLE001
        out.append(("numpy/scipy/PIL", False, str(e)))

    envfile = os.path.join(HERE, "env.json")
    out.append(("env.json", os.path.isfile(envfile),
                "存在" if os.path.isfile(envfile) else
                "缺失 —— 先跑 calibrate.py"))
    envfile2 = os.path.join(HERE, "caps.json")
    out.append(("caps.json", os.path.isfile(envfile2),
                "存在" if os.path.isfile(envfile2) else
                "缺失 —— 先跑 probe_capability.py"))

    want = (recipe.get("env") or {})
    if want.get("origin") or want.get("originpro"):
        out.append(("版本要求(参考)", True,
                    "recipe 记录 origin=%s / originpro=%s（仅供参考，不做硬判）"
                    % (want.get("origin"), want.get("originpro"))))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("recipe")
    ap.add_argument("--dry-run", action="store_true",
                    help="只校验，不启动 Origin")
    ap.add_argument("--json", default="", help="把回放结果写成 JSON")
    a = ap.parse_args()

    base = os.path.dirname(os.path.abspath(a.recipe))
    try:
        r = load_recipe(a.recipe)
    except StepFail as e:
        print("recipe 无效：%s" % e)
        return 2

    print("== recipe: %s ==" % r["name"])
    print("== 环境预检 ==")
    miss = 0
    for name, ok, why in preflight(r):
        print("  %s %-18s %s" % ("ok  " if ok else "MISS", name, why))
        if not ok:
            miss += 1
    print("== 输入检查 ==")
    probs = check_inputs(r, base)
    if not probs:
        print("  全部输入就位")
    print("== 回放 ==")
    runner = Runner(r, base, dry=a.dry_run)
    ok, log = runner.run()

    print("\n结果：%s" % ("成功" if ok else "失败"))
    if a.json:
        d = os.path.dirname(os.path.abspath(a.json))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(dict(recipe=r["name"], ok=ok, dry_run=a.dry_run,
                           log=log, missing=miss,
                           problems=probs, artifacts=runner.artifacts),
                      f, indent=1, ensure_ascii=False)
        print("回放记录 -> %s" % a.json)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
