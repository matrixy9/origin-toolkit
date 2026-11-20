# Origin Toolkit

**在 Windows 上用 Origin 干两件事：把论文里的图复刻成可编辑的 `.opju`，把 `.opju` 做成 GIF/MP4 动图。**

不用在 matplotlib 里重画，不用截图，产物是能继续改数据、改轴、改样式的 Origin 原生工程。

```
参考图 ──▶ 复刻 ──▶ .opju ──┬──▶ 静态图（论文/报告用）
                            └──▶ 动画 ──▶ GIF / MP4（汇报用）
```

两条路都带**可核查的分数**，不是"看着像"。

---

## 5 分钟上手

```bash
# 0. 体检（不启动 Origin，2 秒）
python scripts/okit.py doctor

# 1. 首次使用：标定（每台机器一次，约 5 分钟，需要 Origin）
cd scripts
python probe_capability.py     # → caps.json（能力探针）
python calibrate.py            # → env.json（字号/字宽/墨迹量化）

# 2. 看一眼真东西（约 1 分钟，需要 Origin）
python okit.py demo            # 造图 → 探结构 → 渲帧 → 合成 → 打分
```

`demo` 跑完会在 `scripts/_demo/video/` 留下 `demo.gif`、`demo.mp4` 和
`anim_scorecard.json`（等级 A1）。它跑通 = 整条链路通。

---

## 它能做到什么（都是实测，不是宣称）

| 能力 | 实测结果 | 证据 |
|---|---|---|
| 静态 2D 图复刻 | 6 个案例：5 个 **D1**、1 个 **D2**；MAD 1.5–7.4 @600 dpi | `cases/*/scorecard.json` |
| 复杂版面 | 8 面板 + log 轴 + 13 条色带 + 10 张位图（R3）；3 色带 + 2 照片（Q3） | 同上 |
| 逐帧动画 | 曲线生长、标记点沿曲线移动、峰值引线延时、文字延时、双路拼接、顶部数据表 | `references/animation-worked-example.md` |
| 动画产物验收 | 帧数/尺寸/时长/定格/series 一致性自动判 A0–A2 | `scripts/anim_grade.py` |
| 环境通用性 | 换机器/换 Origin 版本时用**探针**测行为，不靠版本号猜 | `scripts/probe_truths.py`（14 条，约 10 秒） |
| 图形硬规范 | 刻度朝内、四边框、数字与英文 Times New Roman —— 三项独立验收，违反即 D2 | `references/figure-spec.md` |

### 做不到 / 不承诺

| 做不到 | 原因 |
|---|---|
| **像素级完全一致（D0）** | 真实论文图上从未达成过；页面尺寸受 Origin 0.01 in 量化限制（Q3 就差这 1 px） |
| **免标定** | 字号是量化的（11.0/11.2 → 79 px、11.5 → 85 px），字宽与墨迹偏移都是机器相关量 |
| **macOS / Linux** | Origin 只有 Windows 版。非 Windows 上 `okit.py doctor` 会直接告诉你做不了，不会半残运行 |
| **任意 Origin 版本零调整** | 已验证 2026b（本包）与 2024（动画工作流来源）；其他版本请先跑 `probe_truths.py` |

---

## 三条路怎么选

| 你手上的东西 | 走哪条 | 读哪个文件 |
|---|---|---|
| 一张图（PNG/TIFF）+ 数据 | 复刻 | `workflows/replicate.md` |
| 一个已经画好的 `.opju` | 动画 | `workflows/animate.md` |
| 只想评、不想改 | 审计 | `workflows/audit.md` |

两者可以串联，但**中间必须过一次 `check_animatable.py`**：它会按 5 条契约告诉你
这个 `.opju` 缺哪张表、哪几列，而不是等你渲完 125 帧才发现数字悬空。

---

## 安装

```bash
pip install -r requirements.txt
```

- `originpro` 不在 PyPI 上随便装——它随 Origin 安装器提供，需先装好 Origin 本体（商业许可）
- 已验证：Origin 2026b SR2 + originpro 1.1.15 + Python 3.10.11 + numpy 2.2.6 / Pillow 12.3.0
- 动画合成另需 `imageio-ffmpeg`（装不上时 GIF 仍可用，MP4 需要系统 ffmpeg）

---

## 目录

```
origin-toolkit/
├─ SKILL.md                  agent 入口（三条路由）
├─ workflows/                复刻 / 动画 / 审计 的完整流程
├─ scripts/
│   ├─ okit.py               统一入口：doctor / probe / demo / animate
│   ├─ envdetect.py          环境体检（不需要 Origin）
│   ├─ probe_ticks.py        刻度属性实测（哪些开关真能改刻度）
│   ├─ probe_truths.py       Origin 行为探针（14 条）
│   ├─ session.py            会话生命周期 + 写数据回读校验
│   ├─ inspect_ref.py solve_* check_profile.py     量测层（含 solve_ticks 刻度几何）
│   ├─ origin_prims.py figkit.py                   构建层
│   ├─ qa_compare.py certify.py d3_backend.py      验收层（D0–D3）
│   ├─ opju_probe.py check_animatable.py           动画：探结构 + 契约检查
│   ├─ frame_render.py frame_compose.py            动画：渲帧 + 合成
│   ├─ anim_grade.py series_merge.py               动画：验收 + 序列合并
│   ├─ probe_capability.py calibrate.py            标定（每台机器一次）
│   └─ env.json caps.json                          本机实测值（不入库）
├─ references/               Origin API 事实表、能力矩阵、已知极限、判据
├─ cases/                    6 个案例的量测画像与记分卡
└─ examples/                 可直接跑的构建脚本 + 动画配置模板
```

---

## 分级

**复刻（`certify.py`）**：`D0` 像素级（MAD≤2、尺寸精确、>40 像素≤1.5%）／`D1` 结构级（MAD≤10、零 DIFF）／`D2` 布局级／`D3` 仅方法（matplotlib，带水印，永不授 D0/D1）。
三道硬锁：来源不可验证封顶 D2、素材是裁自参考图封顶 D2、D3 永不得 D0/D1。

**动画（`anim_grade.py`）**：`A0` 结构全对 + 末帧与静态图 MAD≤2 ／`A1` 结构全对（或无末帧参考）／`A2` 只证明能播。

分数都写进 JSON，能逐项指到数值。**说不出数值的"看起来对"不算通过。**

---

## 两条硬规矩

1. **不许用版本号推断行为**。所有关键行为都走探针（`probe_truths.py`），测不出来就报"未知"并降级。
2. **不许把失败包装成通过**。缺素材、缺能力、尺寸差 1 px，都要写进分数和报告。

---

## 已知问题（透明列出）

- **刻度线**：已能控制（`solve_ticks.py` 量 → `suppress_axis_ticks` 关原生 → `draw_ticks` 自绘），
  `qa_compare` 也加了"刻度线"一项。2026-11-14 已重跑 `figStat` / `figM4` 两张图：
  - figStat：刻度 `out/6根/21px` → `in/5根/37px`（EXACT），MAD 2.16 → **2.09**
  - figM4：刻度 `out/6根/21px` → 左轴 `in/14根/28px`（PASS）、下轴 `in/16根/27px`（EXACT），MAD 4.14 → **3.70**
  - 未修刻度的旧产物按新判据是 D2；这也是"验收口径缺项 = 假绿"的实例
- 散点形状、虚线相位、右 Y 轴：代码支持但**无案例验证**，属"未测量"
- 动画工作流的原始实现在 Origin 2024 上验证，细节差异见 `references/origin-truths.md` 的 A/B 两列
- `frame_render.py` 的逐帧回读校验只覆盖曲线截断，标记点/引线未逐项校验

## 许可

MIT。技能包内**不含**任何论文图或他人素材，`examples/` 与 `scripts/_demo/` 全部是合成数据。
