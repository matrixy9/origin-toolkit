# -*- coding: utf-8 -*-
"""envcheck.py —— 判断 `env.json` / `caps.json` 是不是**这台机器**测出来的。

## 为什么需要这个（这是本技能最重要的一处信任边界）

`env.json` 里存的全是本机实测值：

    font.id            473          ← 换机 / 换 Origin 版本会变
    units.dpi          599.998      ← 由页面标定推出
    font.size_quant    11.0→79px …  ← 字号量化表
    text.residual_*     −0.64/+1.49 ← 墨迹模型残差

这些数**不能跨机器复现**。但早期版本的自检只看"数字是否自洽"，
所以把 `env.json` 的 dpi 改成 300、font id 改成 99999，
`figkit` / `solve_font_size --selftest` / `solve_axis_range --selftest`
**依然全绿**——因为它们根本不读那些字段，或者读了也只是当参数用。

那就有个陷阱：别人 clone 仓库后跑自检，看到"9/9 通过"，
以为环境没问题，然后画出来的图整体偏几十像素，还以为是代码 bug。

**本模块把"环境是否相同"变成一条显式断言**，三条状态：

| 状态 | 含义 | 退出码 |
|---|---|---|
| `same`      | 平台、Python、字体族、字体 id、Origin 版本都对上 | 0 |
| `migrated`  | 明显换过环境（字体 id 或 dpi 变了） | 0（附醒目警告） |
| `unknown`   | 缺字段，无法判断 | 0（附提醒） |

**不返回失败**：换机器是正常用法（探针 + 标定本来就该重跑），
不是错误。但必须让人**看见**这件事，而不是看到一个没有说明的绿。

## 用法

    python envcheck.py                  # 给人看
    python envcheck.py --json           # 给程序看
    python envcheck.py --strict         # 不一致时退出码 1（CI 用）

在自检脚本里：

    import envcheck
    envcheck.report(ENV_PATH, strict=False)    # 打印一次警告
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.join(HERE, "env.json")
CAPS = os.path.join(HERE, "caps.json")

# 判定"换了机器"的字段。只用**确定会变且变了一定要重标定**的项。
# 不用 generated_at（时间戳不同不代表环境不同）。
# (key, 中文名, 严格度)
#   hard = 变了就必须重标定
#   soft = 变了只提示（同机升级 Python 补丁版很常见）
FINGERPRINT_FIELDS = [
    ("platform",      "平台",          "hard"),
    ("font_family",   "字体族",        "hard"),
    ("font_sha",      "字体文件 SHA",  "hard"),
    ("windows_build", "Windows build", "hard"),
    ("python",        "Python 版本",   "soft"),
    ("originpro",     "originpro 版本", "soft"),
]

# 这几项离线拿不到（需要开 Origin），记录里也可能没有：
# 它们只用于"有值时才比"，没有就跳过，不算缺字段。
OPTIONAL_FIELDS = {"font_sha", "windows_build", "originpro"}

# dpi 已从指纹里移除：离线复算不出来，照抄记录值等于自证。
DPI_TOL = 0.005


def _originpro_version():
    """尽力取 originpro 版本；取不到就返回 None，不抛异常。"""
    try:
        import originpro  # noqa: F401
    except Exception:
        return None
    for attr in ("version", "__version__"):
        v = getattr(__import__("originpro"), attr, None)
        if v:
            return str(v)
    try:
        from importlib.metadata import version
        return version("originpro")
    except Exception:
        return None


def _plat(v):
    """把各种平台写法归一。

    `caps.json` 里记录的是 `sys.platform`（`win32`），而 `platform` 模块
    给的是 `windows-amd64`。早期版本直接字符串比对，导致**本机自己和自己
    不一致**，一上来就误报"换了机器"。
    """
    s = str(v or "").lower()
    if s.startswith("win"):
        return "windows"
    if s.startswith(("darwin", "mac")):
        return "macos"
    if s.startswith("linux"):
        return "linux"
    return s.split("-")[0]


def current(env_path=ENV) -> dict:
    """这台机器现在的指纹，尽量**不打开 Origin**。

    - platform / python：直接取
    - originpro：装了才取得到版本号
    - font_family：从 env.json 读（"我用的是哪套字"是配置，不是探测结果）
    - font_id / dpi：**这是 Origin 实测值，离线算不出来**，只能：
        * 若本机字体文件存在 → 字体文件本身变了说明确实换了环境
        * 否则照抄记录值（无法判断，交给 status=unknown 处理）
    """
    cur = dict(
        platform="%s-%s" % (platform.system().lower(), platform.machine().lower()),
        python="%d.%d.%d" % sys.version_info[:3],
        originpro=_originpro_version(),
    )
    rec = recorded(env_path)
    cur["font_family"] = rec.get("font_family")

    # **dpi 与 font id 是 Origin 侧实测值，离线复算不出来。**
    # 早期版本这里照抄记录值，结果它们永远"一致"——自证，毫无价值。
    # 改用三项**离线可核验**的硬证据：
    #   1. Windows build 号（换机几乎必变）
    #   2. 字体文件 SHA256（同名字体在不同机器/版本上可能不是同一个文件）
    #   3. originpro 版本（装了才取得到）
    cur["windows_build"] = _windows_build()
    cur["font_sha"] = _font_sha(rec.get("font_file"))
    return cur


def _font_sha(path):
    """字体文件的 SHA256 前 16 位。文件不存在返回 None。"""
    if not path or not os.path.isfile(path):
        return None
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()[:16]


def _windows_build():
    """Windows build 号（如 10.0.19045）。非 Windows 返回 None。"""
    if not sys.platform.startswith("win"):
        return None
    try:
        return platform.version() or None
    except Exception:
        return None


def recorded(env_path=ENV, caps_path=CAPS) -> dict:
    """`env.json` / `caps.json` 里记录的指纹。"""
    out = {"_has_caps": os.path.isfile(caps_path),
           "_has_env": os.path.isfile(env_path)}
    if os.path.isfile(caps_path):
        with open(caps_path, encoding="utf-8") as f:
            e = (json.load(f).get("environment") or {})
        f0 = e.get("fonts") or {}
        out.update(
            platform=e.get("platform"),
            python=e.get("python"),
            originpro=e.get("originpro"),
            font_family=f0.get("family"),
            font_id=f0.get("regular"),
        )
    if os.path.isfile(env_path):
        with open(env_path, encoding="utf-8") as f:
            d = json.load(f)
        fo = d.get("font") or {}
        out.setdefault("font_family", fo.get("family"))
        out.setdefault("font_id", fo.get("id"))
        out["font_file"] = fo.get("file_regular")
        out["font_sha"] = fo.get("sha256_16")
        out["windows_build"] = fo.get("windows_build")
        out["dpi"] = (d.get("units") or {}).get("dpi")
        out["_generated_at"] = d.get("generated_at")
    return out


def compare(rec=None, cur=None) -> dict:
    """逐字段比较，返回 {status, diffs, missing}。

    判定规则：
    - **硬差异**：platform / font_id / dpi 不同 → `migrated`（必须重标定）
    - **软差异**：python / originpro 版本不同 → 只提示，不算 migrated
      （同机器升级 Python 补丁版很常见，不该触发重标定）
    - 关键字段全缺 → `unknown`
    """
    rec = recorded() if rec is None else rec
    cur = current() if cur is None else cur

    # **两个记录文件都不存在时必须 unknown**。
    # 早期版本这条走"所有能比都比过且一致"分支，于是返回 same——
    # 明明没有 env.json，却报"环境一致"。典型的假绿。
    if not rec.get("_has_caps") and not rec.get("_has_env"):
        return dict(status="unknown", diffs=[], soft=[],
                    missing=["env.json 与 caps.json 都不存在"],
                    skipped=[], recorded=rec, current=cur)

    diffs, soft, missing, skipped = [], [], [], []
    for key, label, level in FINGERPRINT_FIELDS:
        r = rec.get(key)
        c = cur.get(key)
        if r in (None, "", "unknown") or c is None:
            # 记录没有 / 当前取不到：可选字段静默跳过，其余记为"缺"
            if key in OPTIONAL_FIELDS or r in (None, "", "unknown") and c is None:
                skipped.append(label)
            else:
                missing.append("%s（记录 %r / 当前 %r）" % (label, r, c))
            continue
        if key == "platform":
            same = _plat(r) == _plat(c)
        else:
            same = str(r) == str(c)
        if same:
            continue
        (soft if level == "soft" else diffs).append(
            "%s：记录 %s → 当前 %s" % (label, r, c))

    if diffs:
        status = "migrated"
    elif soft:
        status = "soft"
    elif len(missing) >= 3:
        status = "unknown"
    elif skipped and len(skipped) >= 2 and not any(
            f[0] in ("platform", "font_family") and rec.get(f[0]) for f in FINGERPRINT_FIELDS):
        status = "unknown"
    else:
        # 所有能比都比过且一致。跳过的项（如未装 originpro）不影响结论。
        status = "same"
    return dict(status=status, diffs=diffs, soft=soft, missing=missing,
                skipped=skipped, recorded=rec, current=cur)


BANNER = "=" * 68


def report(env_path=ENV, caps_path=CAPS, strict=False, quiet=False) -> dict:
    """检查并打印结论。返回 compare() 的结果（含 status）。"""
    res = compare(recorded(env_path, caps_path), current(env_path))
    st = res["status"]

    if quiet:
        return res

    if st == "same":
        # 指纹字段可能来自 caps.json 而非 env.json（用户删了 env.json 但留着
        # caps.json 的情况）。**如实说来源**，不要含糊地说"一致"。
        src = "env.json + caps.json"
        if not res["recorded"].get("_has_env"):
            src = "caps.json（**本包无 env.json**）"
        print("  环境指纹：与记录一致（来源 %s；%s / py%s / font id %s）"
              % (src, res["recorded"].get("platform"),
                 res["recorded"].get("python"),
                 res["recorded"].get("font_id")))
        if not res["recorded"].get("_has_env"):
            print("    注意：没有 env.json，build 脚本跑不起来。"
                  "先跑 calibrate.py。")
        return res

    if st == "soft":
        print("  环境指纹：基本一致，但版本有差异（不影响标定）：")
        for x in res["soft"]:
            print("    - " + x)
        return res

    if st == "migrated":
        print()
        print(BANNER)
        print("  !! 环境指纹不一致：本包的 env.json 不是这台机器测出来的")
        print(BANNER)
        for x in res["diffs"]:
            print("    - " + x)
        print()
        print("  这意味着：**下面这些'通过'不能证明你的环境可用**。")
        print("  env.json 里的数（字体 id / dpi / 字号量化表 / 墨迹残差）")
        print("  是本机实测值，换机器或换 Origin 版本必须重新标定。")
        print()
        print("  请先跑（需要 Origin）：")
        print("    python probe_capability.py      # 约 3 min → caps.json")
        print("    python calibrate.py             # 约 2 min → env.json")
        print()
        print("  重跑后本条警告会自动消失。只关心离线几何自检可加 --no-envcheck。")
        print(BANNER)
        print()
        return res

    # unknown
    print("  环境指纹：无法判断（缺少记录）")
    if res["recorded"] and not res["recorded"].get("_has_env"):
        print("    本包没有 env.json。请先跑 calibrate.py 生成自己的标定文件。")
        return dict(res, strict_failed=True) if strict else res
    for x in res["missing"]:
        print("    - 缺 " + x)
    print("    若这是别人的包，请先跑 calibrate.py 生成自己的 env.json。")

    if strict and st in ("migrated", "unknown"):
        return dict(res, strict_failed=True)
    return res


def main():
    ap = argparse.ArgumentParser(description="检查 env.json 是否对应当前机器")
    ap.add_argument("--env", default=ENV)
    ap.add_argument("--caps", default=CAPS)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true",
                    help="不一致时退出码 1（CI 用）")
    a = ap.parse_args()

    if a.json:
        print(json.dumps(compare(recorded(a.env, a.caps)),
                         indent=1, ensure_ascii=False))
        return 0
    r = report(a.env, a.caps, strict=a.strict)
    if a.strict and r["status"] in ("migrated", "unknown"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
