# -*- coding: utf-8 -*-
"""okit —— Origin Toolkit 的统一入口（给不用 agent 的人也能跑）。

四个子命令，覆盖"装得上 → 测得准 → 跑得通 → 出得片"：

    python okit.py doctor                 # 环境体检（不启动 Origin，2 秒）
    python okit.py probe                  # 行为探针（需要 Origin，约 10 秒）
    python okit.py demo                   # 端到端演示：造图 → 探 → 渲 → 合 → 评
    python okit.py animate cfg.json       # 按配置出 GIF/MP4（隐含渲染+合成+验收）

设计原则：每个子命令都**先自检再干活**，缺依赖就说缺什么、下一步敲什么命令，
绝不"跑到一半报一个看不懂的 traceback"。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable


def run(script: str, *args, env_extra=None) -> int:
    """用**同一个解释器**跑子脚本，保证依赖一致（换解释器最容易踩）。"""
    cmd = [PY, "-u", os.path.join(HERE, script)] + [str(a) for a in args]
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if env_extra:
        env.update(env_extra)
    print("\n$ %s" % " ".join([os.path.basename(script)] + [str(a) for a in args]))
    return subprocess.call(cmd, env=env)


def need_origin(quiet=False) -> bool:
    """Origin 能不能起：只看 originpro 能否导入 + 注册表里有没有装。"""
    import envdetect
    items = {i["key"]: i["status"] for i in envdetect.diagnose()}
    ok = items.get("originpro") == "ok" and items.get("origin") in ("ok", "warn")
    if not ok and not quiet:
        print("需要 Origin：originpro=%s，origin=%s"
              % (items.get("originpro"), items.get("origin")))
        print("先跑 `python okit.py doctor` 看清缺什么。")
    return ok


def cmd_doctor(a) -> int:
    import envdetect
    rc = envdetect.main(["--json"] if a.json else [])
    if rc == 0:
        print("\n下一步建议：")
        print("  1) 换新机器/新版本 → python okit.py probe （10 秒，确认行为与文档一致）")
        print("  2) 想马上看到成品 → python okit.py demo （约 1 分钟，需要 Origin）")
    return rc


def cmd_probe(a) -> int:
    if not need_origin():
        return 3
    return run("probe_truths.py", *(["--json", a.json] if a.json else []))


def cmd_demo(a) -> int:
    if not need_origin():
        return 3
    work = os.path.abspath(a.work)
    os.makedirs(work, exist_ok=True)
    opju = os.path.join(work, "demo.opju")
    cfg = os.path.join(work, "demo_cfg.json")

    steps = [
        ("生成示例工程", lambda: run("demo_build_opju.py", "--out", opju)),
        ("探测工程结构", lambda: run("opju_probe.py", opju, "--out",
                                os.path.join(work, "probe.json"))),
        ("可动画性检查", lambda: run("check_animatable.py",
                                os.path.join(work, "probe.json"),
                                "--nframes", a.nframes)),
        ("逐帧渲染", lambda: run("frame_render.py", "--config", cfg)),
        ("合成 GIF/MP4", lambda: run("frame_compose.py", "--config", cfg)),
        ("验收打分", lambda: run("anim_grade.py", cfg)),
    ]
    # demo 配置在这里生成，n 帧与宽度都可调；帧数少是为了 1 分钟内跑完
    import json
    cfg_data = {
        "_comment": "okit demo 自动生成的配置。字段含义见 examples/animation_config.example.json",
        "opju": opju, "work_copy": os.path.join(work, "_anim_src.opju"),
        "graph": "Demo",
        "frames_dir": os.path.join(work, "frames"),
        "series_out": os.path.join(work, "series.json"),
        "width": a.width, "nframes": a.nframes,
        "label_order": ["L1", "L2", "L3"],
        "curves": [{"book": "Data", "cols": [1, 2, 3], "labels": ["L1", "L2", "L3"]}],
        "trails": [{"book": "Markers", "step": 5, "cursor": True,
                    "groups": [{"x": 0, "y": 1, "curve": 0},
                               {"x": 2, "y": 3, "curve": 1},
                               {"x": 4, "y": 5, "curve": 2}]}],
        "guides": [{"book": "Guides",
                    "groups": [{"cols": [0, 1, 2], "reveal": 26},
                               {"cols": [3, 4, 5], "reveal": 20},
                               {"cols": [6, 7, 8], "reveal": 33}]}],
        "texts": [{"name": "Text", "layer": 1, "reveal": 0},
                  {"name": "Text1", "layer": 1, "reveal": 26}],
        "restore_final": True,
        "test_frames": [0, a.nframes // 2, a.nframes - 1],
        "out_dir": os.path.join(work, "video"),
        "right": {"frames_dir": os.path.join(work, "frames"),
                  "pattern": "f%03d.png", "crop": "auto"},
        "content_height": 620, "gap": 36,
        "table": {"enabled": False},
        "series_file": os.path.join(work, "series.json"),
        "duration_ms": 130, "hold_frames": 10,
        "gif_width": 720, "gif_colors": 128,
        "make_mp4": True, "make_gif": True,
        "mp4_name": "demo.mp4", "gif_name": "demo.gif",
        "keep_frames": True,
    }
    with open(cfg, "w", encoding="utf-8") as f:
        json.dump(cfg_data, f, ensure_ascii=False, indent=2)
    print("demo 配置：", cfg)

    for name, fn in steps:
        print("\n" + "=" * 66)
        print("· %s" % name)
        print("=" * 66)
        rc = fn()
        if rc != 0:
            print("\n!! 第 %r 步失败（退出码 %d）。修好它再重跑 okit demo。" % (name, rc))
            return rc
    print("\n✓ demo 全部通过。产物：")
    for f in ("demo.gif", "demo.mp4", "anim_scorecard.json"):
        p = os.path.join(work, "video", f)
        if os.path.isfile(p):
            print("   %s  (%.1f MB)" % (p, os.path.getsize(p) / 1e6))
    return 0


def cmd_animate(a) -> int:
    if not need_origin():
        return 3
    rc = run("frame_render.py", "--config", a.cfg, *(["--test"] if a.test else []))
    if rc != 0 or a.test:
        return rc
    rc = run("frame_compose.py", "--config", a.cfg)
    if rc != 0:
        return rc
    return run("anim_grade.py", a.cfg, *(["--static-ref", a.static_ref] if a.static_ref else []))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="okit", description="Origin Toolkit：复刻静态图 / 做逐帧动画")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("doctor", help="环境体检（不需要 Origin）")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("probe", help="Origin 行为探针（需要 Origin，约 10 秒）")
    p.add_argument("--json", default="truths.json")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("demo", help="端到端演示（需要 Origin，约 1 分钟）")
    p.add_argument("--work", default=os.path.join(HERE, "_demo"))
    p.add_argument("--nframes", type=int, default=40)
    p.add_argument("--width", type=int, default=800)
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("animate", help="按 config 出 GIF/MP4")
    p.add_argument("cfg")
    p.add_argument("--test", action="store_true", help="只渲 test_frames 几帧")
    p.add_argument("--static-ref", default="")
    p.set_defaults(func=cmd_animate)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n中断")
        sys.exit(130)
