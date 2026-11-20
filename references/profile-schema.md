# profile.json 契约

> `profile.json` 是"参考图 → 构建"的唯一事实来源。build 脚本不许回头再读
> 原图猜任何数字；**所有数字必须能在这里找到出处**。

## 为什么要有这个文件

两个已完成案例的教训：build 脚本里散着 200+ 个魔数（`0.312`、`147.5`、
`(253,245,240)`……），其中约 1/3 的来源在会话里已经查不到了。后果是
改一个参数时不知道该同步改哪里，只能整轮重跑对比。

`profile.json` 把"我认为参考图是什么"显式写下来，可 diff、可复核、
可交给另一个人（或另一个 AI）接着做。

## 两段式：measured / assumed

```json
{
  "measured": { ... },   // 程序量的，可复现
  "assumed":  { ... }    // 人/agent 判的，必须标"未验证"
}
```

**这条分界是硬约束。** 任何进入 `assumed` 的数字，在验收报告里必须
标注来源；任何声称来自 `measured` 的数字，必须能由 `inspect_ref.py`
重跑复现。

R3 案例里"缩略图源帧"这一块 MAD≈28，一直到最后一轮才发现是"猜的"
被当成了"量的"。如果当时分成两段，第一天就能看出来。

## measured 段

由 `inspect_ref.py` 产出，字段如下。

### canvas

| 字段 | 含义 | 注意 |
|---|---|---|
| `w_px`, `h_px` | 参考图像素尺寸 | 导出时必须对齐，否则 D0 直接失格 |
| `dpi` | 假定 dpi | 参考图**不带** dpi 元数据，是推断的 |
| `w_in`, `h_in` | 物理尺寸 | 由 `w_px / dpi` 推 |
| `assumed_physical` | 是否用了默认 dpi | `true` 时必须在 assumed 里复核 |

**dpi 不可靠。** 同一个像素尺寸，600 dpi 是 13.2×8.1 in，300 dpi 是
26.5×16.2 in，两者在 Origin 里画出来的**版面比例完全一样**，
但字号会差一倍（因为字号单位是 pt，pt 是物理量）。
所以 dpi 猜错 = 所有字号差一倍，这是最容易犯也最容易被忽略的错。

**判 dpi 的办法**：找一条已知字号的文字（通常是图注），用
`text.size_bands` 的行高去对 `fs_table`，选出唯一能让行高落在整数
字号上的 dpi。

### background

```json
{"color": [255,255,255], "uniform": true, "corners": {...}}
```

`uniform=false` 说明四角颜色不一致——页面不是纯色（有底色带盖到了角落），
或者图被裁过。这种情况必须先处理，否则后面所有"非背景掩膜"都不准。

### palette

`[{rgb, px, frac}]`，按面积降序，已排除背景。

**只给颜色，不给用途。** 程序无法判断 `(214,39,40)` 是曲线还是图例文字。
用途必须由 agent 在 `assumed.roles` 里指定。

### frame

最大轴框矩形的 L/T/R/B 与检测到的长线条数。

`n_row_lines` / `n_col_lines` 远大于 4 时（Q3 实测 18/18），说明这张图
有**多个面板**共用坐标轴，或者有底色带的水平边界被当成了轴框线。
必须人看一遍再决定 `frame` 用哪一组。

### panels

`[{left,top,right,bottom,w,h,px}]`，非背景连通域的外接框。

单面板图会得到 1 个（整个绘图区）；多面板图得到 N 个。
**注意**：如果面板之间没有间距，这里会合并成 1 个 —— 此时要靠
`frame.n_row_lines` 或人眼判断网格。

### text.size_bands

```json
[{"h": 66, "n": 18, "h_lo":64, "h_hi":68,
  "fs_if_full": 9.0, "fs_if_xheight": 16.6, "likely": "ambiguous"}]
```

- `h`：行高（该行最高字的墨迹高，px）
- `n`：这一档有多少行
- `fs_if_full`：若该行含上下伸部（p/g/y/大写），对应字号
- `fs_if_xheight`：若该行只有 x 高字符，对应字号
- `likely`：`full` / `ambiguous`

**字号无法从行高唯一确定。** 16pt 的 `"ace"` 与 8pt 的 `"Hg"` 墨迹高
几乎相同（64 vs 59 px）。所以每个档位天然有两个候选，agent 必须
结合内容（是否有降部字符、是否全大写、是否轴标题）来选一个，
并把选择写进 `assumed.font_sizes`。

### 行高换算字号会失败的两个真实情形

**情形一：文字根本不是 Origin 画的。** 两个已完成案例都用了同一手法——
**导出 PNG 之后再用 PIL 把缩略图/局部放大图贴上去**（R3 的 8 个内嵌缩略图、
Q3 的 2 张照片）。这些区域的"行高"是栅格图像里的像素，与 Origin 字号
毫无关系。判据：该区域在 `image_regions` 里 → 跳过字号推断。

**情形二：Origin 整体缩放了页面文字。** 同一个工程里，每多一个"远小于
页面"的图层，Origin 会把**页面内所有文本对象**整体缩小。R3 实测：
10 个缩略层时全局 **0.79×**，把这些图层去掉后恢复 1.0×。
后果是 `fs=12` 的文字在图上量出来是 9.5pt 的行高，任何基于行高的字号
推断都会偏小 21%。

**规避**：缩略图不做成小图层，而是导出后合成。这样图层数不变，
全局比例恒为 1.0。`known-limits.md` 里把这条列为 M1 的**硬约束**。

R3 的实测偏差正是这两条叠加的结果：

| 实测行高 | 推算字号（full/xh） | 真值 | 说明 |
|---|---|---|---|
| 57 | 7.8 / 14.8 | **12** | 两列都不对 |
| 79 | 10.8 / 20.0 | **15** | 偏低 28% |
| 103 | 14.1 / 24 | **16** | 偏低 12% |

所以 `fs_if_full` / `fs_if_xheight` 只能当**排序线索**（同一张图内
相对大小可信），绝对值必须由 agent 结合案例知识确定，或者由
**反向标定**（先按候选字号画一次，量出实际行高，再解方程）确定。

### band_regions / image_regions

- `band_regions`：大面积单色块（底色带、填充区）。**只对独立实色有效**；
  透明度叠加出的渐变色会漏，需要人补。
- `image_regions`：高熵块（照片/位图）。判据是"64×64 块内颜色种类 > 120"，
  纯色和渐变都远低于此。

## assumed 段

由人/agent 写，**每个字段都要带 `source`**。

```json
{
  "assumed": {
    "physical_size_in": {"value": [13.238, 8.117], "source": "inferred from dpi=600"},
    "roles": {
      "curves": [{"rgb": [31,127,129], "label": "V1", "axis": "left", "style": "solid"}],
      "bands":  [{"rgb": [240,248,248], "x_range": [...], "y": "to_next_curve"}],
      "text":   [{"rgb": [0,0,0], "role": "ticks_and_labels"}]
    },
    "font_sizes": {"tick": 10, "axis": 13.5, "panel": 15, "legend": 11},
    "assets": {"photo_a": {"path": "photos/a.png", "crop_from_ref": true}},
    "unverified": [
      "图例文字字号取 11pt：行高 66px 对应 9.0 或 16.6，选 11 是因为...（此处必须写理由）"
    ]
  }
}
```

### 强制规则

1. **`unverified` 里每写一条，验收报告里必须能查到对应项。** 不允许
   "猜了但不声明"。
2. **图片素材必须声明来源。** Q3 的两张照片是从参考图本身裁的
   （824×1365），这在学术复刻里是**必须明示**的事——否则读者会以为
   作者提供了原始照片。
3. **颜色用途必须完整。** `palette` 里每个 `frac > 0.2%` 的色都要有归属，
   否则 build 时一定漏画。

## 与验收的衔接

`qa_compare.py` 读 `profile.json`，逐项比对：

| profile 字段 | 验收项 | 阈值 |
|---|---|---|
| `canvas.w_px/h_px` | 尺寸 | 必须完全相等（D0/D1） |
| `background.color` | 底色 | 逐通道 ≤1 |
| `palette[*].rgb` | 主色 | 逐通道 ≤3 |
| `frame` | 轴框位置 | ±3 px |
| `panels[*]` | 面板 bbox | ±3 px |
| `band_regions[*]` | 色带 bbox | ±3 px |
| `image_regions[*]` | 图片位置 | ±2 px |
| `text.size_bands[*].h` | 行高 → 字号 | ±1 px（行高） |
| 全图 | MAD / >40 比例 | 见分级表 |

## 生成流程

```bash
# 1. 量
python inspect_ref.py REF.png --width-in 13.238 --out profile.measured.json

# 2. 人工补 assumed（agent 读图 + 结合案例知识）
#    产物 profile.json = {measured: ..., assumed: ...}

# 3. 校验（可选，P4 提供）
python check_profile.py profile.json
```

## assumed 里的三条图形硬规范字段（必填）

对应 `references/figure-spec.md`。以前这三项没进 schema，结果"没声明就默默走默认"，
刻度画反了六个月才被发现。

| 字段 | 类型 | 取值 | 来源 |
|---|---|---|---|
| `tick_direction` | str | `in` / `out` / `both` / `none` | `solve_ticks.py` 量测 `ticks.json` 的 `y.direction` |
| `frame_edges` | dict | `{"top":bool,"bottom":bool,"left":bool,"right":bool}` | `solve_ticks.py` 的 `frame_edges` |
| `font.family` | str | 默认 `Times New Roman`（中文另注 宋体/黑体） | `env.json` 的 `font.family` |

`check_profile.py` 缺这三项会给 WARN（不是 ERROR，兼容老案例），
但**新案例必须写**；`qa_compare` 会把它们和产物的量测值逐项对，对不上判 DIFF。
