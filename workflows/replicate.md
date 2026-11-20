> 本文件是 `origin-toolkit` 的**静态复刻**工作流。入口与路由见 `../SKILL.md`。
> 所有路径都相对本技能根目录；脚本在 `../scripts/`，案例在 `../cases/`。

# Origin 图件复刻

## 这是什么

输入一张参考图（PNG/TIFF，最好 600 dpi）+ 原始数据，输出一个 **Origin
工程**，里面是真实可编辑的曲线、填充、文字、图片对象，不是一张贴图。

关键点：这里解决的问题不是"画出相似的图"，是**在另一台机器、
另一个人手上，用可复现的步骤得到可核查的结果**。所以整套流程的重心在
「量测 → 校准 → 构建 → 验收」四步的可复现性上，而不是在绘图技巧上。

## 适用范围（先确认，不符就直接说做不了）

**能做（有实测案例）**：静态 2D 图；单/多面板网格；折线 +
填充色带 + 文字标注 + 位图插图（缩略图、照片）。

**已实测**：散点符号、虚线、图例、右侧 Y 轴（P8 双轴图）；
柱状 + 误差棒（Stat 案例，**两者均为自绘**——原生误差棒与柱宽
在探针下全部无效）；4 面板（2x2）+ 右下面板双 Y 轴的组合（M4 案例）。

**仍然只是代码支持、无案例验证**：>8 面板、箱线图。用之前先做最小验证：
拿它画一个只有该特征的小图，用
`qa_compare` 确认，再往复杂图上加。不要假设"代码里有 = 能画对"。

**不做**：3D 曲面、等值线/热图、极坐标、箱线图。遇到这些直接拒绝——
硬做出来只能是不像的东西，浪费时间且误导人。

---
**已完成的六个案例**（这是全部实证范围，别外推）：

| 案例 | 面板 | 特征 | 结果 |
|---|---|---|---|
| Easy | 1 | 线性轴、2 曲线、1 标注 | D1（MAD 4.50） |
| Mesh | 1 | 双 Y 轴、散点、虚线、图例 | D2（MAD 2.98，文字完整度项触发） |
| R3 | 8 | log 轴、13 色带、10 位图 | D1（MAD 7.39） |
| Q3 | 1 | 3 色带、2 位图（裁自参考图） | D2（MAD 1.54，素材封顶） |
| Stat | 1 | 柱状 + 误差棒（均自绘） | D1（MAD 2.16） |
| M4 | 4 | 2x2 + 右下面板双 Y 轴、每面板独立缩放 | D1（MAD 4.14） |

**D0 从未在真实盲测中出现过。** 达到 D0 需要人工逐像素标定字号与间距，
自动流程稳定落在 D1。

## 先跑通环境，再谈复刻

```bash
cd <skill>/scripts
python probe_capability.py      # 15 项能力探针 → caps.json（约 1~3 min）
python calibrate.py             # 数值标定 → env.json（约 2 min）
python figkit.py                # 9 项几何自检，不需要 Origin
python solve_font_size.py --selftest   # 6 项字号反解闭环
python solve_axis_range.py --selftest  # 2 项轴范围反解闭环
python selftest_origin.py       # 12 项文字模型回代
python selftest_prims.py        # 15 项原语集成
```

七个都绿了再开始。**不要跳过**：`env.json` 里的常数是后面所有定位的
基准，标定没做出来的话，文字会整体偏几十像素，而你会以为是代码 bug。

`probe_capability.py` 与 `calibrate.py` 只在**换机器/换 Origin 版本**时
才需要重跑。结果是可以提交进版本库的（`caps.json` / `env.json`）。

## 四步流程

### 第 1 步：量（inspect_ref.py）

```bash
python inspect_ref.py REF.png --width-in 13.238 --out profile.measured.json
python check_profile.py profile.json --split
```

产出 `profile.json`，分 `measured`（量的）与 `assumed`（判的）两段。

**`assumed` 段必须由你补全**，程序判不出来：

- 每种颜色的**用途**（曲线 / 色带 / 文字 / 图例）
- 每个字号 —— **用 `solve_font_size.py` 反解，不要信 `inspect_ref` 的推算**
- 位图素材的来源（原始照片 / 裁自参考图）

### 字号：先反解，别猜

`inspect_ref.py` 按行高推算的字号误差可达 20%（实测真值 11pt，推算给
8.3 或 15.5）。正确做法是量**完整字串**的墨迹框，然后反解：

```bash
python solve_font_size.py --text "1600" --ink-w 123 --ink-h 61
python solve_font_size.py --text "(a)"  --ink-w 117 --ink-h 94 --bold
```

两个约束（宽、高）都给最准；只能给一个时，**优先给宽**（高度受升降部
影响大）。工具会报"量化邻域"——Origin 把字号量化到整数像素，邻域里的
字号产出一模一样，取哪个都行。

**前提**：量测的 bbox 必须是**纯文字块**。把面板边框框进去会让宽度虚高
40% 以上，反解出完全错误的字号（P6 实测：w=228 而非 144，解出 19.5 而非 16）。
不确定时先跑 `solve_font_size.py --selftest` 确认工具本身是准的。

### 图形硬规范（每次开工先对一遍）

`references/figure-spec.md` 里那三条是**验收项**，不是建议：

1. **刻度朝内** —— `solve_ticks.py` 量出方向，`draw_ticks` 自绘（见下一节）
2. **加框（四边框）** —— Origin 默认就是四边框，但必须量：`ticks.json` 的
   `frame_edges` 四边都为 true 才算对；缺边用 `ensure_frame_edges()` 补，
   多的边删不掉（参考图是 L 形轴时，先跟用户说清楚做不到）
3. **Times New Roman** —— 数字和英文一律；`dtext` 内部会 `ensure_font()` 校验
   `font("Times New Roman") == env.font_id`，不一致直接停（静默回落成 Arial
   时图上只是"看着不太一样"，靠 MAD 抓不住）

### 刻度线：必须先关原生、再自绘（最容易被忽略的一步）

```bash
python solve_ticks.py REF.png --profile profile.json --out ticks.json
```

输出每根轴的 `direction`（in/out）、`count`、`length_px`、`spine_px`、`positions_px`。

**为什么非做不可**：Origin 的刻度方向**改不动** —— `tickdir` / `tickstyle` /
`ticks=0` / `minorticks` 全是 noop（实测见 `references/origin-truths.md` 4.5），
默认朝外，而多数论文图朝内。以前六个案例全部没管这件事，结果：
Stat 参考图 `in/5根/37px`、复刻图 `out/6根/21px`，但 MAD 只差 2.16，
于是被判 D1 —— 直到 `qa_compare` 加了"刻度线"这一项，同一张图立刻掉到 D2。

构建时两步（顺序不能反）：

```python
op.lt_exec("win -a <Graph>; layer -s 1;")   # 数据层
P.suppress_axis_ticks(op, "xy")             # 只有 majorticks=0 真能关掉
P.draw_ticks(op, ovl, ax, (W_PX, H_PX), "y", (panel["left"], 0),
             positions_px, tk["length_px"], tk["direction"],
             width_px=tk["spine_px"], env=env, start_offset_px=tk["spine_px"])
```

`start_offset_px` 不能省：`profile.json` 的面板矩形取轴框**外沿**，参考图量到的
刻度从轴框**内沿**开始，差一个轴框厚度（实测 6 px；不传就是 32 vs 37）。

### 坐标范围：也反解，别写死

`xlim` / `ylim` 是 build 脚本里**最容易写死又最容易写错**的两个数。
P6 手写过 `(0, 67)` / `(0, 540)`，其中 `540` 是错的（真值 `530.1`），
因为它落在 D0 阈值之外、又在 D1 阈值之内，所以**一路没被发现**。

正确做法：**你读刻度数字，工具算范围**。

```bash
# 先看工具找到哪些刻度块（确认没有把轴标题算进来）
python solve_axis_range.py --profile p.json --panel 1 --debug

# 再反解（y 轴从下到上，x 轴从左到右给数字）
python solve_axis_range.py --profile p.json --panel 1     --y-labels 0 100 200 300 400 500     --x-labels 0 10 20 30 40 50 60

# 直接出 JSON 给 build 脚本读
python solve_axis_range.py --profile p.json ... --json > axis.json
```

它同时**自动判别线性轴 / log 轴**（拟合两种模型比残差，不靠目测间距）。
build 脚本里改成 `XLIM = (ax["x"]["left_value"], ax["x"]["right_value"])`。

**不支持的边界**：`10²` / `10³` 这类科学计数法刻度会被切碎（上标独立成块），
块数对不上时工具**报错退出**并列出四种原因，不会给凑合的结果。

详见 `references/profile-schema.md`。**判错这里，后面全错。**

### 第 2 步：建（自己写 build 脚本）

**不要从零写**。骨架是：

```python
import envlib as E, figkit as K, origin_prims as P
E.kill_origin()
op = E.start(show=False)
env = K.Env()                       # 读 env.json
gp = op.new_graph("Fig"); E.set_page(op, gp, w_in, h_in)
gl = gp[0]
ax = P.make_bare(op, gl)            # 关键：把图层扩出页面，去掉轴框

# 1) 面板矩形与坐标范围 —— 全部来自量测，不写数字
ax_json = json.load(open("axis.json", encoding="utf-8"))   # solve_axis_range.py 产出
XLIM = (ax_json["x"]["left_value"],  ax_json["x"]["right_value"])
YLIM = (ax_json["y"]["bottom_value"], ax_json["y"]["top_value"])
P.set_axis(op, gl, left=PL["left"], top=PL["top"], width=PL["w"],
           height=PL["h"], xlim=XLIM, ylim=YLIM)
# 2) 曲线（先建成 plot，再用 set_style 设样式）
P.add_plot(op, "Book", "colX", "colY")
P.set_style(...)
# 3) 色带（必须是 fill plot，不能用矩形）
# 4) 文字（一律走 P.dtext，坐标用**页面像素**）
P.dtext(op, gl, ax, "name", "文字", (x_px, y_px), fs, env, bold=True)
# 5) 导出
E.shot(gp, "out.png", w_px)
```

三条硬规矩：

1. **任何几何常数都不能内联在 build 脚本里**。全部来自 `env.json` 或
   `profile.json`。内联的常数 = 下一个改不动的地方。
2. **图层坐标 ≠ 页面坐标**。`make_bare()` 之后必须用
   `figkit.overlay_axes()` / `Axes.frac_to_page` 换算，否则文字飞出去。
3. **色带用 fill plot，不用矩形**。矩形恒在曲线之上，会挡住数据。

### 第 3 步：验（qa_compare.py）

```bash
python qa_compare.py profile.json out.png --out-dir qa/
```

它**不含任何图件专属常数**——基准全来自 `profile.json`。换图件就换
profile，不用改脚本。

### 第 4 步：认证（certify.py）

```bash
python certify.py profile.json out.png --md report.md
```

给出 D0–D3 等级。规则见 `references/grading.md`，三条硬锁：

- D3（matplotlib 通道）**永远拿不到 D0/D1**
- 来源必须**结构可验**（文件名 / PNG 元数据 / 同目录 `.opju`）
- 有替代素材 → 最高 D2

## 没有 Origin 怎么办

跑 `replay_recipe.py --dry-run` 的环境预检，会告诉你缺什么。

确实没有 Origin 时用 D3 通道：

```bash
python d3_backend.py profile.json out.png
```

产物会被强制标记为 `_matplotlib_D3`，认证必然是 D3。
**这是刻意设计**：D3 只证明"方法可复现"，不证明"复刻了原图"。
不要拿 D3 的产物声称 D0/D1。

## 一定要先读的三件事

| 文件 | 为什么必须读 |
|---|---|
| `references/known-limits.md` | 哪些差距**已经证明修不了**。不读会重复踩别人踩过的坑 |
| `references/capability-matrix.md` | Origin 哪些属性有效、哪些是 noop。不读会写出"设了但没生效"的代码 |
| `references/grading.md` | 什么时候可以声称成功。不要自己发明标准 |

## 构建顺序（必须按这个来，顺序错了会得到一张空白图）

```
1. 规划图层
     色带层[i]  ← 先建（在下）
     数据层[i]  ← 后建（在上）
     覆盖层     ← 最后建（在最上，放文字/图片）
2. 每个数据层设矩形（set_axis，只设 left/top/width/height）
3. 画色带（fill plot，只画在色带层）
4. 画曲线（只画在数据层）
5. **最后**才设轴范围（set_axis 带 xlim/ylim/logy）
6. 删自动标题（label -r）
7. 覆盖层画文字/图片
8. 导出 → qa_compare → certify
```

三条理由（都是实测，见 `known-limits.md` 附录 A）：

- **多面板时色带层要先建**：z 序 = 图层创建顺序，后建的在上会完全遮住
  先建的。单面板不需要拆层——同一图层里 fill 和曲线可以共存
  （`selftest_prims` 的 `curve_on_top` 就是这条的断言）。
- **轴范围必须最后设**：`add_plot` 会把轴重置成默认 0..10，不是数据范围。
- **覆盖层用 `make_bare()`，数据层绝对不能用**：它会把 `type` 设成 1、
  范围设成 0..1，把 log 轴和你的 `xlim/ylim` 全部覆盖掉。

## 最容易犯的二十二个错（都是实测踩出来的）

1. **`showaxes=0` 去不掉轴框**。轴线一直在画（实测残留 13 万黑像素）。
   只能把图层扩到页面外（`make_bare`）。
2. **`\b()` 是下标不是粗体**。只有 `\B()` 是粗体。
3. **原生刻度线根本不存在**。`ticks=1/5` 是 noop，刻度线必须自绘。
4. **同一条 `set` 里 `-w` 会让 `-pf` 静默失效**。填充会掉，且无报错。
   一条 `set` 一个选项。
5. **多图层会全局缩放文字**。多个"远小于页面"的图层会让页面内所有
   文字缩小（实测 0.79×）。缩略图不要做成小图层，导出后用 PIL 合成。
6. **`set` 必须先激活图层，且在同一批命令里**。`layer -s N;` 单独执行
   会被切走，之后的 `set` 落到别的图层却返回 True。
7. **同一列加到多个图层后绘图名不唯一**（都叫 `Book1_A`），
   `set_style` 必须显式传 `layer=`，否则只有第一个面板上色。
8. **`add_plot` 的 sheet 必须是工作表对象**，传字符串会静默返回 None。
9. **`GraphObject` 没有 `Remove()`**，删自动标题要用 `label -r XB`。
10. **`-wp` 才是线宽，`-w` 是连线开关**。写错的话所有曲线恒为 1 px。
11. **刻度数字不是图对象**，`label -r` 删不掉。自绘刻度前必须
    `layer.x.showlabels=0` + `layer.y.showlabels=0`，否则图上有两套数字
    （表现为"每个刻度旁多出一个 0"）。
12. **`save_fig` 只认宽度**，高度由内容决定。`make_bare()` 把图层扩到页外
    后，导出图会比页面高（实测 3360 → 3403）。必须传 `out_h` 裁回。
13. **列名别用 `X` / `A` 这类单字母**。它们撞 Origin 内部保留名：
    `add_plot` 当时正常，一旦 `set_axis` 设范围，曲线被**静默重绑定成
    y=x**，Y 轴标题退回 `X`，全程无报错。用 `cycle`/`stress`/`time`。
14. **数据图层不能用 `make_bare()`**。它会把轴范围改成 -3..106，
    之后再 `set_axis` 是按扩后大图层算百分比，曲线只画出前一半。
    `make_bare` 只给覆盖层用。
15. **`refresh;` 返回 False 且无效**；`rescale;` 会覆盖手设的轴范围。
    设完范围不需要额外刷新，`layer -s N` 重新激活即可。
16. **轴标题不能用 `layer.x.label$ = "..."` 设**（实测 `exec=False`）。
    自动标题只能 `label -r XB/XT/YL` 删掉，然后手绘。
17. **右 Y 轴没有原生开关**。`layer.y.position=2` / `layer.y.side=2` /
    `layer.y2.show=1` 等 7 个候选**全部 `exec=True` 但像素零变化**。
    双 Y 轴的做法是：第二图层给独立的 `ylim`，右轴的刻度数字与标题**手绘**。
18. **`Legend.show=0` 无效**，隐藏自动图例要用 `label -r Legend`。
    手工图例的**线样**不能用 `draw -l`（不渲染），
    要建一个微型图层（轴 0..1、画平线、`layer.x/y.thickness=0`）
    再 `delete_auto_titles`，否则列名会变成轴标题画到主图上。
19. **`make_bare()` 会把 `showlabels` 重新打开**。它改了图层矩形，
    Origin 把这当成"重置显示配置"。顺序必须是：先 `make_bare`，
    **再**关一次 `showlabels` / 跑一次 `delete_auto_titles`，
    否则原生刻度和你手绘的叠成两列（实测 MAD 8.15 → 4.14，缺字 33 → 6）。
20. **误差棒没有原生支持**。`set %C -eb`、`layer.plot1.errorbar.show`、
    `plotxy -eb` 全部 `exec=False`；`layer -eb` 与
    `wks.col3.type=N`（N=0..7，建图前设）共 16 组 `exec=True` 但像素零变化。
    用 `add_errorbar_segments()` 自绘（线段 + `nan` 断点）。
21. **柱宽属性根本没暴露**。`set %C -bw` 各种值零变化，`-bw 30` 和
    `-g 10/30/50` 会**删掉整根柱子**。theme 访问器穷举 40 个键，
    只有 `color`/`line.width`/`symbol.size`/`transparency`。
    用 `add_bar_series()`（阶梯数据 + 填充）精确控制宽度。
22. **`kind='c'` 才是柱，`'b'` 会 `KeyError`**。

第 6~9 条是冷启动盲测暴露的：一个只读 `SKILL.md` 的执行者用这套方法
做同族新图，第一次跑出 MAD 35.66（比已完成案例差一个数量级）。
说明**接口契约比绘图技巧更容易出事**。

## 交付什么

- `<name>.opju`（Origin 工程，主产物）
- `<name>.pdf`（矢量）
- `<name>_600dpi.png`（位图）
- `profile.json`、`recipe.json`、`expected.json`
- `report.md`（认证报告，含未验证项清单）

**未验证项必须随报告交付。** 不许"猜了但不说"。

## 用词

这条流程里有几个词有严格含义，别混用：

- **量测**（measured）：程序跑出来的，可复现、可 diff
- **判定**（assumed）：人或 agent 判的，必须标来源
- **复刻**：重建了 Origin 工程
- **重画**：只是画了一张像的图（D3）

把"重画"说成"复刻"是本流程里最严重的错误。
