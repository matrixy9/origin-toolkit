# 实现层：figkit 与 origin_prims

> 这一层是把"量到的数"变成"Origin 里的对象"。它的存在是为了让每个图件
> 的 build 脚本只剩**版式装配**，不再各自实现几何与写入。

## 分层

```
env.json            calibrate.py 产出，本机常数
   ↓
inspect_ref.py      参考图 → profile.measured（面板/文字/色带/位图）
solve_font_size.py  墨迹宽高 → 字号（6 项闭环自检）
solve_axis_range.py 刻度像素位置 → xlim/ylim + 线性/log 判别（2 项闭环自检）
   ↓
figkit.py           纯算术，不依赖 Origin，可单测（9 项自检）
   ↓
origin_prims.py     写 Origin 对象，需要活的实例（15 项集成验收）
   ↓
build.py            每个图件自己的版式（不共享）
```

上面三个是**量测层**：把参考图上的像素变成数值。它们的共同原则是
**不让 agent 估数**——字号靠反解、轴范围靠反解、面板矩形靠量测。
build 脚本里出现任何字面几何常数都算 bug（P7 之前 `YLIM = (0, 540)`
写错了 1.9%，因为落在 D1 阈值内，一路没被发现）。

**分界线**：`figkit` 里一行 Origin 调用都不能有；`origin_prims` 里一行
版式判断都不能有。历史教训是两个案例的 build 脚本各有 20+ 个函数，
其中 12 组功能等价但实现不同，改一处就漂一处。

## 两处契约冲突的裁决

| 冲突 | R3 | Q3 | 裁决 | 理由 |
|---|---|---|---|---|
| `ink_px` 返回值 | `(w, h)` | `(w, h, ox, oy)` | 统一返回 `Ink`（w/h/ox/oy/px/lines），`__iter__` 兼容只解 2 个值的旧调用 | ox/oy 必须给出，否则无法把"行框锚定"的文字对齐到"墨迹目标位置" |
| `add_text` 坐标 | 页面 % | 数据坐标 | 统一用**页面坐标**；数据坐标经 `Axes.data_to_page()` 显式换算 | 页面坐标与图层布局无关；用数据坐标时改图层矩形文字会跑位 |

## 坐标系统（三套，必须显式）

```
page    页面百分比，(0,0)=左上。参考图量到的就是这个
ax frac 图层内轴比例，(0,0)=轴左下，y 向上
data    用户数据坐标
```

三者互转只能经过 `figkit.Axes`。**不允许**在 build 脚本里手写
`(x - xmin) / (xmax - xmin)` —— 两个已完成案例各有 3 处手写，其中一处
漏了 log 轴分支，导致该面板全部标注偏移。

### 覆盖层陷阱

`origin_prims.make_bare()` 把图层扩到 `(-3, -3, 106, 106)`。此后：

```
图层坐标 ≠ 页面坐标
```

直接拿"页面像素 / 页面尺寸"得到的百分比写进 `add_label` 会让文字飞出画布
（实测 dx 偏 147 px、dy 偏 1740 px，且**差分图完全为零**，因为文字在画外）。
必须用 `figkit.overlay_axes()` 换算。

## 文字定位模型（最终版）

```
ink_left = anchor + PIL.ox + residual_x      常规 -0.64 / 粗体 +0.20
ink_top  = anchor + PIL.oy + residual_y      常规 +1.49 / 粗体 +4.49
```

`residual_y` 还有字号修正：`fs >= 20` 时额外 `+1.0`。

旋转 90° 走另一套（因为锚点语义变了）：

```
ink_left - anchor = +PIL.oy
ink_top  - anchor = +5
```

**唯一入口**是 `figkit.anchor_for_ink(...)`。build 脚本不该自己算锚点——
历史上有 5 处各写一版，模型一变全部失配。

### 一个隐蔽的坑

`origin_prims.dtext()` 里，传给 `anchor_for_ink` 的必须是**未加富文本标记的
纯文本**。传 `\B(Fig. 3)` 会让 PIL 去量这些括号，宽度暴涨、ox 完全错位，
粗体 dx 偏 +3~+5 px。代码里用 `plain=` 参数显式区分。

## Origin 行为清单（写进代码注释的那些坑）

| 现象 | 原因 | 对策 |
|---|---|---|
| 页面一直有黑框 | `show/showaxes/ticks/axis=0` **都关不掉轴线** | 图层扩到页面外 + `Legend.show=0` |
| 填充消失 | 同一条 `set` 里的 `-w` 会让 `-pf` 静默失效 | 一条 `set` 一个选项 |
| 矩形没画出来 | `draw -r {…}` 无效（返回 False） | `draw -b` + `PutX/PutDX` |
| `draw -img` 失败 | 路径是 MSYS 风格 `/tmp/…` | 必须盘符绝对路径 |
| 找不到新图片对象 | `%Z` 恒为空串 | 对象名差集 |
| 样式设不上 | 数据图不是图对象，真实名是 `<簿名>_<列短名>` | 用 `plot.get_str("name")` |
| 粗体变下标 | `\b()` 是下标（宽 300→479px） | 只有 `\B()` 是粗体 |
| `layer -s` 插错图层 | GLayer 无 `GraphObjects/GetPage` | 用 `layer.obj`（底层 COM） |

## 验收

```bash
python solve_font_size.py --selftest    # 6 项，字号反解闭环
python solve_axis_range.py --selftest   # 2 项，轴范围反解闭环
python figkit.py                        # 9 项，无 Origin
python selftest_origin.py               # 12 项，文字回代 ≤2px
python selftest_prims.py                # 15 项，原语集成
```

`selftest_prims` 的第一项永远是 `clean_page`（断言空页黑像素 < 200）。
这一条没通过时，后面所有量测都不可信——整轮调试就是被它坑的。
