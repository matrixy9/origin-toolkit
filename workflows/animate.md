> 本文件是 `origin-toolkit` 的**动画**工作流。入口与路由见 `../SKILL.md`。
> 脚本在 `../scripts/`：`opju_probe.py` / `frame_render.py` / `frame_compose.py` / `series_merge.py` / `check_animatable.py` / `anim_grade.py`

# 把 Origin 图做成动图（逐帧动画）

## 两条路线，先选对

| 路线 | 什么时候用 | 代价 |
|---|---|---|
| **原生帧（推荐）** | 用户已有画好的 `.opju` | 样式与静态图逐像素一致；125 帧约 3–4 min |
| matplotlib 重画 | 没有 `.opju`，或用户明确要换风格 | "没那么好看"。已有案例里被用户当场否掉过一次 |

**只要用户手里有 `.opju`，就走原生帧。** 重画等于把用户调了半天样式的成果丢掉。

## 交付物

一张 GIF（替换 PPT 里那张）、一个 MP4（无调色板损失，投影更清晰）、
一张静止帧用于版式核对。可选：双路合成视频、顶部数据表格。

---

## Step 1 · 探测结构

```bash
python scripts/opju_probe.py <file.opju> --out probe.json
```

输出：页面列表、每张表的 `shape`、列标签（L/U/C）、前几行值、每层 `plot_list()`、
图对象的 `text`/位置、轴标题文本。

**先读这份 JSON 再写配置，不要凭猜测填列号。** 重点确认四件事：

1. 曲线绑定在哪几列 → `curves.cols`
2. 球标记 / 辅助线在哪张表 → `trails.book` / `guides.book`
3. 峰值数字是**文本对象**还是**数据标签**（数据标签挂在 plot 上，数据清零就消失；
   文本对象必须自己 `SetText`）
4. 有没有墙体/杂数据列（会被误当曲线截断）

然后跑一次可动画性检查：

```bash
python scripts/check_animatable.py probe.json
```

它按下面 5 条契约判"能不能动、缺什么"：

| # | 契约 | 不满足会怎样 |
|---|---|---|
| 1 | 曲线列的列名不是 Origin 保留名（`X/A/B/C/D`），且有 long name | 设轴范围后曲线被静默重绑定成 y=x |
| 2 | 标记点单独一张表，每条曲线一组连续的 x/y[/z] 列 | 没法把"到期的点"和"当前游标点"分开写 |
| 3 | 峰值引线单独一张表，每组（竖线+标签）连续 3 列 | 隐藏要写整组，散落就没法切 |
| 4 | 要按时刻显隐的文字是独立 Text 对象、位置固定 | 用数据标签的话，数据一清零数字就没了 |
| 5 | 末帧能完全还原（不靠 `wks.nrows` 截断） | 减掉的行回不来，末帧永远比原图少一段 |

## Step 2 · 写配置

```bash
cp examples/animation_config.example.json cfg.json
```

```jsonc
{
  "opju": "source.opju",           // 永远在副本上操作，原文件不碰
  "work_copy": "out/_anim_src.opju",
  "graph": "Graph2",
  "width": 1500,                   // 只给宽度，高度按页面比例
  "nframes": 125,
  "label_order": ["L1","L2","L3","L4"],   // 表格按这个顺序读，不是列顺序
  "curves":  [{"book":"Book1","cols":[1,3,5,7],"labels":["L4","L3","L2","L1"]}],
  "trails":  [{"book":"SphereMarkers","step":5,"cursor":true,
               "groups":[{"x":0,"y":1,"z":2,"curve":0}]}],
  "guides":  [{"book":"PeakGuides","groups":[{"cols":[0,1,2],"reveal":79}]}],
  "texts":   [{"name":"Text2","layer":1,"reveal":79}],
  "restore_final": true,
  "test_frames": [0,31,79,124]
}
```

**列顺序陷阱**：图上从上到下的 L1…L4，**不等于**工作表列顺序。真实案例里
`Book1` 的 B/D/F/H 是 **L4/L3/L2/L1**（反序）。核对办法：比对各列最大值与已知峰值
（0.6294@31 是 L1、0.4049@49 是 L2）。搞反了表格会把 L1 显示成 L4 的数——
第一版就是这么错的，靠看图才发现。

`assets` 里的 `_comment` 说得很清楚：**所有数字都是某个真实案例的实测值**，
是默认值不是通用常数。

## Step 3 · 逐帧渲染（需要 Origin）

```bash
python scripts/frame_render.py --config cfg.json --test    # 先出 test_frames 几帧
python scripts/frame_render.py --config cfg.json           # 全量
```

产出 `frames/f000.png …` + `series.json`（含列顺序与序列，供第 4 步表格用）。

每帧做四件事，顺序固定：

1. **曲线**：`原值[:m+1] + NaN` → Origin 显示 `--`，线干净断开
2. **轨迹**：已到期的定点取 `m//step+1` 个，再加一枚当前游标点 `(m, A[m])`，其余 NaN
3. **辅助线**：`m >= reveal` 才还原该组**全部列**，否则整组写 0
4. **静态文本**：`SetText(原文 if m>=reveal else "")`

性能：1500 px 宽约 **1.6–1.8 s/帧**（125 帧 ≈ 222 s）；2400 px 约 7 s/帧。
导出本身会触发重绘，不需要额外 `refresh`。

**帧里不要带任何文字。** 时间、数值、表格全部留到第 4 步——否则每换一次版式就要重渲一遍。

> **图形硬规范同样适用**（`references/figure-spec.md`）：刻度与轴框来自那个
> `.opju` 本身（先按复用规范把图画对再做动画，否则每一帧都带着同样的错）；
> 表格与叠加文字一律 Times New Roman（`frame_compose.py` 默认 `times.ttf`）。

## Step 4 · 合成（不需要 Origin）

```bash
python scripts/frame_compose.py --config cfg.json --test   # 只出 probe_frames 预览
python scripts/frame_compose.py --config cfg.json          # GIF + MP4
```

支持：单路 / 双路（左：逐帧实拍标注；右：Origin 帧，可 `crop:"auto"` 自动裁白边）／
顶部数据表（第一行列名带层色，后续每行一个量，左侧单独一块 `T [min]`）／
`_{f}` 下标、`^{2}` 上标／所有坐标按**实测字宽**算，改字号不用手调。

## Step 5 · 验收（必须跑，别靠眼看）

```bash
python scripts/anim_grade.py cfg.json
```

| 等级 | 判据 |
|---|---|
| **A0** | 帧数与时长精确；末帧与静态原图 MAD ≤2；表格数值逐帧与数据一致；双路同帧同步 |
| **A1** | 帧数/尺寸/时长正确；末帧 MAD ≤10；无压字、无裁切、无行列错位 |
| **A2** | 只有"能播"，无可核查证据 |

人工仍要看三张图：`0 / 峰值 / 末帧` 拼一起，检查文字压线、裁切、行列错位。

> **已知的正常现象，别当 bug 修**：GIF 报 125 帧而 MP4 报 135 帧是正常的
> （Pillow `optimize=True` 把末尾重复帧并进前一帧的 `duration=1430`）；
> 固定位置的文本对象会被曲线尖峰短暂压住，那不是渲染错误。

---

## 硬约束（全部来自实测，别再踩）

| 项 | 结论 |
|---|---|
| 写 missing | 只能 `from_list()` 整列或单格 `cell(r,c)=0/0`。写 0 会掉到轴底 |
| 静默失败 | `col(2)[40:125]=0`、`range rr=...; rr[40:125]=0` 不报错且无效，**必须回读** |
| `wks.nrows` | 只能减不能加，且会连带截断墙体/标签列 → 逐帧动画一律不用 |
| 激活窗口 | 枚举 `doc -e G` 前 `win -a <GraphName>;`；保存前图窗口必须活动 |
| 改文字 | `GraphObjects(nm).SetText()`；`set_lt_str` 遇反斜杠会吞引号 |
| 读文字 | `GetStrProp("text")`；`o.text` 常返回 None |
| `get_lt_var` | **不存在**。只有 `get_lt_str`/`set_lt_str`/`set_lt_var`/`lt_exec` |
| 进程 | `Origin64.exe`（不是 `Origin.exe`）；结束必须 `op.exit()`，否则下次 `op.open` 挂起 |
| MP4 | `yuv420p` 要求宽高都是偶数；奇数高度会 Broken pipe 且 stderr 为空 |
| GIF 调色板 | 取**中段帧**量化，全片共用，`dither=NONE`。照片类内容压缩很差 |
| 中文路径 | 只用 `PIL.Image.save`，`cv2.imwrite` 静默失败 |
| 表格单位 | 一律方括号 `[]`；英文一律 Times New Roman |

## 与复刻工作流串联

```
参考图 ──(workflows/replicate.md)──▶ .opju ──(本文件)──▶ 动图
```

复刻侧的产物要满足 Step 1 那 5 条契约，否则动画会卡住。给复刻脚本加
`--animatable` 时它会额外建好标记点表、引线表和独立文本对象。
