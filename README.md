# origin-figure-replication

**把论文里的图，变成可以继续编辑的 Origin 工程。**

给它一张参考图，它反解出坐标范围、字号、面板矩形、配色，在 Origin 里重建一份
`.opju`，再和原图逐像素比对，给出一个可核查的复刻等级。

产物是 Origin 原生工程文件——不是截图，不是图片替换，是能继续改数据、改轴、
改样式的真图。

```
参考图  →  量测  →  反解  →  构建 Origin 工程  →  像素比对  →  分级认证
          inspect_ref  solve_*   origin_prims      qa_compare    certify
```

![参考图与 Origin 复刻结果并排对比：MAD 2.16，差异 >40 的像素 1.09%，认证等级 D1](docs/compare.png)

左为参考图，右为复刻产物导出的 PNG。两边都是 5400×3600 @600 dpi，
逐像素 MAD 2.16，差异 >40 的像素占 1.09%，全部落在图形边缘的抗锯齿带上。
右边的曲线、柱子、误差棒、文字、轴框都是 Origin 对象，`.opju` 里可以逐条改。

## 为什么值得用

### 它解决的是一个真实存在、但没人系统记录过的问题

Origin 的 Python API 有大量**"返回 True 但什么都没做"**的静默失败。
脚本跑完没有报错，图却没变——这是 Origin 自动化最难跨过的一道坎。

这个项目把踩过的坑全部记录成了可执行的护栏，你现在可以直接跳过它们：

| 你以为的写法 | 你以为的效果 | 实际发生的事 |
|---|---|---|
| `-w 10` | 线宽 10pt | **`-w` 是连线开关**，线宽恒为 1px |
| `layer -s 3` 然后 `set` | 样式设到 3 号图层 | 图层没激活，样式落到别处，**返回 True** |
| `plot.name = "x"` | 改名成功 | 返回 True，**名字没变** |
| 列名叫 `X` / `A` | 正常折线 | **设轴范围后曲线变成 y=x**，无报错 |
| 数据图层用 `make_bare()` | 让图层可画文字 | 轴范围被改成 -3..106，曲线只画一半 |
| `refresh;` | 强制重绘 | 返回 False，无效 |
| `set %C -eb ...` | 给曲线加误差棒 | 语法不认；**Origin 侧根本没有误差棒开关** |
| `set %C -bw 30` | 把柱子调窄 | **整根柱子消失** |
| `make_bare()` 之后不再关标签 | 干净页面 | 刻度叠成两列 |

**50 条这样的记录**，每一条都带实测数据和判据，全部在
[`references/known-limits.md`](references/known-limits.md)。光这一份文档，
就够省掉你几周的排查。

### 它给出的是等级，不是"画得像"

大多数"AI 画图"给你一张图，你自己看。这个项目给你一个**可核查的分数**：

| 等级 | 含义 | 判据 |
|---|---|---|
| **D0** | 像素级 | MAD ≤ 2、尺寸完全一致、差异 >40 的像素 ≤1.5%、零 DIFF |
| **D1** | 结构级 | MAD ≤ 10、零 DIFF，文字逐块核对齐全 |
| **D2** | 布局级 | 面板/色带/位图位置正确 |
| **D3** | 方法级 | 只复刻方法，用 matplotlib 出图（带水印，永不授 D0/D1） |

判定器有三道硬锁：来源不可验证的一律封顶 D2；素材是从参考图裁的封顶 D2；
D3 产物永远不能拿 D0/D1。**分数不能自己刷。**

### 数字

| 案例 | 版面 | 覆盖特征 | MAD | 差异 >40 | 等级 |
|---|---|---|---|---|---|
| Stat | 单面板 | 柱状 + 误差棒 | **2.16** | 1.09% | **D1** |
| Q3 | 单面板 | 3 色带 + 2 位图 | **1.54** | 1.08% | **D2** |
| Mesh | 单面板 | 双 Y 轴 + 散点 + 虚线 + 图例 | **2.98** | 1.47% | **D2** |
| Easy | 单面板 | 线性轴 + 2 曲线 + 标注 | **4.50** | 2.80% | **D1** |
| M4 | 4 面板 2x2 | 每面板独立缩放 + 右下面板双 Y 轴 | **4.14** | 1.99% | **D1** |
| R3 | 8 面板 | log 轴 + 13 色带 + 10 位图 | **7.39** | 4.34% | **D1** |

MAD 2.16 是**灰度差**（满量程 255 的 0.85%），不是空间偏移。
要建立尺度感的话：这张图是 600 dpi，1 像素 = 0.042 mm，
差异集中在抗锯齿边缘，印刷和屏幕演示都看不出来。

## 快速开始

```bash
pip install -r requirements.txt
```

首次使用先标定（约 5 分钟，每台机器必须做一次）：

```bash
cd scripts
python probe_capability.py      # 14 项能力探针 → caps.json（15 条原语）
python calibrate.py             # 数值标定 → env.json
```

然后跑一遍端到端演示：

```bash
python examples/run_demo.py --level stat      # 柱状 + 误差棒
python examples/run_demo.py --level multi4    # 4 面板 + 双 Y 轴
```

它会依次做完 造参考图 → 量测 → 反解 → 构建 → 比对 → 认证，最后打印：

```
--- 6/6 分级认证 ---
    等级 = D1   来源 = origin_native

--- 附：反解值 vs 生成时的真值 ---
    xlim 左   反解    -0.0073   真值     0.0000   相对差 0.0073
    xlim 右   反解     7.0073   真值     7.0000   相对差 0.0010
    ylim 上   反解    56.1784   真值    56.1000   相对差 0.0014
```

**轴范围反解误差 ≤0.2%**（零起点的轴下限会多留约 0.06 的余量），你可以自己核。

## 工作流

```
① 量                          ② 建                      ③ 验            ④ 认证
inspect_ref.py                origin_prims.py            qa_compare.py   certify.py
  ├ 面板矩形                     ├ set_axis                ├ 轴框位置        ├ D0–D3
  ├ 13 种字体行高                ├ add_plot                ├ 色带/位图        ├ 三道硬锁
  ├ 配色表                       ├ add_bar_series          ├ 文字逐块核对     └ 来源判定
  └ 色带 / 位图区域               └ add_errorbar_segments   └ MAD / >40
       ↓                              ↑
solve_axis_range.py            solve_font_size.py
  反解 xlim/ylim/右轴            反解字号
```

**没有一个数字是猜的**：轴范围、字号、面板矩形、刻度位置全部由工具
从参考图反解（`solve_axis_range` / `solve_font_size`），构建脚本只做组装。
换一张图，重量一次、重新组装即可——两个完整示例见
[`examples/`](examples/)。

## 能做什么

- **版面**：单面板到 8 面板，2x2 网格，独立缩放
- **坐标轴**：线性 / log，双 Y 轴（左右各自的范围与刻度）
- **曲线**：实线、虚线、散点、分段线、空心/实心符号
- **填充**：色带、面积填充、柱状（宽度精确可控）
- **误差棒**：对称/非对称，帽宽可控
- **文字**：横排、竖排、粗体、上下标，字号自动反解
- **位图**：照片/插图定位，误差 ≤1px
- **图例**：多行、自定义线样

所有产物都是 Origin 原生对象，能在 Origin 里继续编辑。

## 环境要求

- Windows
- Origin 2019+（实测 2026b）与配套的 `originpro` 包
- Python 3.9+（实测 3.10.11）
- `numpy` / `pandas` / `Pillow`

`originpro` 随 Origin 安装器提供，不在 PyPI 上。

## 文档

| 文件 | 内容 |
|---|---|
| [`SKILL.md`](SKILL.md) | 完整工作流、构建顺序、22 条实测陷阱 |
| [`references/known-limits.md`](references/known-limits.md) | **50 条静默失败记录**，每条带判据与实测数据 |
| [`references/grading.md`](references/grading.md) | D0–D3 判定细则与三道硬锁 |
| [`references/capability-matrix.md`](references/capability-matrix.md) | 18 项原语的能力矩阵 |
| [`references/implementation.md`](references/implementation.md) | 实现架构与量测层设计 |
| [`references/profile-schema.md`](references/profile-schema.md) | profile.json 字段规范 |

## 自检

```bash
python scripts/figkit.py                     # 字号/墨迹换算 9 项
python scripts/solve_font_size.py --selftest # 字号反解 6 项闭环
python scripts/solve_axis_range.py --selftest# 轴范围反解 2 项闭环
python scripts/envcheck.py                   # 环境指纹核对
python scripts/selftest_prims.py             # 15 项原语集成验收（需 Origin）
```

全部离线项可在没有 Origin 的机器上跑。

## 协议

MIT
