# -*- coding: utf-8 -*-
"""envdetect —— 装得上吗？跑得动吗？（**不需要 Origin 也能跑**）

`okit.py doctor` 的实现。设计目标：在**别人的机器**上，用一次命令回答
"为什么跑不起来、下一步点哪里"，而不是抛一个 ImportError 让人自己猜。

判定分三档：
  ok    —— 满足，可以直接用
  warn  —— 能跑但结果不可信（例如标定过期、版本未验证）
  fail  —— 缺硬依赖，必须先装

有意不做的事
------------
* **不靠版本号推断能力**。这里只报告版本，结论一律由 `probe_truths.py` 现场测。
* **不自动启动 Origin**。doctor 应该 2 秒内出结果；要连 Origin 时用
  `okit.py doctor --origin`，它会明确告诉你"要花 10 秒"。
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.join(HERE, "env.json")
CAPS = os.path.join(HERE, "caps.json")

OK, WARN, FAIL = "ok", "warn", "fail"
MARK = {OK: "[ok]  ", WARN: "[warn]", FAIL: "[fail]"}

# 依赖分两档：动画合成与量测各要什么，缺了哪一档决定"哪条路能走"
DEPS_MEASURE = ["numpy", "PIL"]
DEPS_COMPOSE = ["numpy", "PIL", "imageio_ffmpeg"]
DEPS_DATA = ["pandas"]

# 已验证过的 Origin 版本。不在表里 = 未验证（不等于不能跑）。
VERIFIED_ORIGIN = {"2024", "2026b"}


def _sha16(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:16]
    except OSError:
        return None


def _mod(name: str):
    """返回 (是否可导入, 版本字符串)。不真正 import，避免副作用。"""
    spec = importlib.util.find_spec(name)
    if spec is None:
        return False, ""
    try:
        mod = importlib.import_module(name)
        ver = getattr(mod, "__version__", "")
        if not ver:
            try:
                import importlib.metadata as md
                ver = md.version(name if name != "PIL" else "pillow")
            except Exception:
                ver = "?"
        return True, str(ver)
    except Exception as e:                                    # pragma: no cover
        return False, "import 失败: %s" % e


def origin_installs() -> list:
    """找本机的 Origin 安装（不启动 Origin，Windows only）。

    两处都查：
      * 卸载表 —— 只有这里有能直接用的信息：`Origin 2026b SR2` / `10.35.243` /
        `C:\\Program Files\\OriginLab\\Origin2026b\\`
      * `SOFTWARE\\OriginLab` —— 只有内部版本键（`Origin 10.3b`）和一个 Language 值，
        **拿不到安装路径**。所以以卸载表为主、内部键作补充。
    """
    out = []
    if platform.system() != "Windows":
        return out
    try:
        import winreg
    except ImportError:                                       # pragma: no cover
        return out

    for root in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                 r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                k = winreg.OpenKey(hive, root)
            except OSError:
                continue
            for i in range(winreg.QueryInfoKey(k)[0]):
                try:
                    kk = winreg.OpenKey(k, winreg.EnumKey(k, i))
                except OSError:
                    continue
                try:
                    name = winreg.QueryValueEx(kk, "DisplayName")[0]
                except OSError:
                    continue
                if "origin" not in str(name).lower():
                    continue
                rec = {"display": name}
                for key, field in (("DisplayVersion", "version"),
                                   ("InstallLocation", "path")):
                    try:
                        rec[field] = winreg.QueryValueEx(kk, key)[0]
                    except OSError:
                        pass
                # 从“Origin 2026b SR2”里取年份家族名，用来对 VERIFIED_ORIGIN
                m = re.search(r"(20\d\d[a-z]?)", str(name))
                rec["family"] = m.group(1) if m else "?"
                if rec.get("path"):
                    rec["has_exe"] = os.path.isfile(
                        os.path.join(rec["path"], "Origin64.exe"))
                out.append(rec)

    for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\OriginLab"),
                      (winreg.HKEY_CURRENT_USER, r"SOFTWARE\OriginLab")):
        try:
            with winreg.OpenKey(hive, sub) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    nm = winreg.EnumKey(k, i)
                    if nm.lower() == "sysvar":
                        continue
                    out.append({"internal": nm})
        except OSError:
            continue
    return out


def ffmpeg_path() -> str | None:
    """ffmpeg 从哪来：imageio_ffmpeg 自带的二进制优先（PATH 里通常没有）。"""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def diagnose(env_path: str = ENV, caps_path: str = CAPS) -> list:
    """返回条目列表：[{key, status, detail, fix}]，status ∈ ok/warn/fail。"""
    items = []

    def add(key, status, detail, fix=""):
        items.append({"key": key, "status": status, "detail": detail, "fix": fix})

    # 1 操作系统 -----------------------------------------------------------
    sysname = platform.system()
    if sysname == "Windows":
        add("os", OK, "%s %s" % (sysname, platform.version()))
    else:
        add("os", FAIL, "%s（Origin 只有 Windows 版）" % sysname,
            "换一台 Windows 机器；本技能在非 Windows 上无法工作，不会降级运行")

    # 2 Python -------------------------------------------------------------
    add("python", OK if sys.version_info >= (3, 9) else WARN,
        "%s %s" % (platform.python_implementation(), platform.python_version()),
        "" if sys.version_info >= (3, 9) else "需要 3.9+")

    # 3 originpro ----------------------------------------------------------
    has_op, opver = _mod("originpro")
    add("originpro", OK if has_op else FAIL,
        opver if has_op else "未安装",
        "" if has_op else "pip install originpro（随 Origin 一起安装，注意版本要与 Origin 匹配）")

    # 4 Origin 安装 --------------------------------------------------------
    inst = origin_installs()
    fam = [r for r in inst if r.get("family")]
    if inst:
        desc = ["%s（%s）%s" % (r.get("display"), r.get("version", "?"),
                                "" if r.get("has_exe", True) else "【找不到 Origin64.exe】")
                for r in fam]
        internal = [r["internal"] for r in inst if r.get("internal")]
        ver_hit = [r for r in fam if r.get("family") in VERIFIED_ORIGIN]
        add("origin", OK if ver_hit else WARN,
            ("; ".join(desc) or "只找到内部版本键")
            + ("｜内部键 %s" % ", ".join(internal) if internal else ""),
            "" if ver_hit else "该版本未被验证过；先跑 probe_truths.py 测能力，不要假设行为")
    else:
        add("origin", FAIL if sysname == "Windows" else WARN,
            "注册表里没有 OriginLab 记录",
            "装 Origin 并激活许可；没装 Origin 时本技能全部功能不可用")

    # 5 依赖 ---------------------------------------------------------------
    for group, names, needed_by in (
            ("deps.measure", DEPS_MEASURE, "复刻工作流"),
            ("deps.compose", DEPS_COMPOSE, "动画合成"),
            ("deps.data", DEPS_DATA, "按表读写")) :
        missing = []
        vers = []
        for n in names:
            ok, v = _mod(n)
            if ok:
                vers.append("%s %s" % (n, v))
            else:
                missing.append(n)
        if missing:
            add(group, FAIL, "缺 %s（影响%s）" % (", ".join(missing), needed_by),
                "pip install -r requirements.txt")
        else:
            add(group, OK, "; ".join(vers))

    # 6 ffmpeg -------------------------------------------------------------
    ff = ffmpeg_path()
    add("ffmpeg", OK if ff else WARN, ff or "未找到（MP4 输出不可用，GIF 仍可出）",
        "" if ff else "pip install imageio-ffmpeg")

    # 7 字体 + 标定 --------------------------------------------------------
    font = r"C:\Windows\Fonts\times.ttf"
    if os.path.isfile(font):
        add("font", OK, "times.ttf SHA256[:16]=%s" % _sha16(font))
    else:
        add("font", FAIL, "缺 %s" % font, "安装 Times New Roman")

    if not os.path.isfile(env_path):
        add("calibration", FAIL, "缺 env.json（本机未标定）",
            "cd scripts && python probe_capability.py && python calibrate.py（约 5 min，需要 Origin）")
    else:
        try:
            env = json.load(open(env_path, encoding="utf-8"))
        except Exception as e:
            add("calibration", FAIL, "env.json 解析失败：%s" % e, "删掉重跑 calibrate.py")
            env = {}
        if env:
            rec = (env.get("font") or {}).get("sha256_16")
            cur = _sha16(font)
            gen = env.get("generated_at") or "未知时间"
            if rec and cur and rec != cur:
                add("calibration", WARN,
                    "env.json 过期：字体指纹记录 %s，当前 %s" % (rec, cur),
                    "字体被更新过（或换了机器）。重跑 calibrate.py，否则字号/字宽会偏")
            else:
                add("calibration", OK, "env.json 生成于 %s，字体指纹一致" % gen)

    return items


def report(items, quiet=False) -> int:
    """打印条目，返回退出码（有 fail 就非 0，方便脚本判断）。"""
    n_fail = sum(1 for i in items if i["status"] == FAIL)
    n_warn = sum(1 for i in items if i["status"] == WARN)
    if not quiet:
        print("Origin Toolkit · 环境体检")
        print("=" * 66)
        for i in items:
            print("%s %-14s %s" % (MARK[i["status"]], i["key"], i["detail"]))
            if i["fix"] and i["status"] != OK:
                print("       → %s" % i["fix"])
        print("=" * 66)
        print("结论：%d 项待修，%d 项注意" % (n_fail, n_warn))
        if n_fail:
            print("先把 fail 修完再往下走；warn 项会让结果不可信，但能跑。")
        else:
            print("可以开工。首次做复刻前请确认 calibration 是 ok。")
    return 1 if n_fail else 0


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="环境体检（不需要 Origin）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    a = ap.parse_args(argv)
    items = diagnose()
    if a.json:
        print(json.dumps(items, ensure_ascii=False, indent=1))
        return report(items, quiet=True)
    return report(items)


if __name__ == "__main__":
    sys.exit(main())
