# 图形硬规范（所有由本技能生成的图都必须满足）

这三条不是"建议"，是**验收项**。违反任意一条，`qa_compare` 会判 DIFF，等级直接掉到 D2。

| # | 规范 | 量测来源 | 实现 | 验收项 |
|---|---|---|---|---|
| 1 | **刻度朝内**（`in`） | `solve_ticks.py` 量参考图 → `ticks.json` | `suppress_axis_ticks()` + `draw_ticks()` | `刻度线(左轴)` / `刻度线(下轴)` |
| 2 | **加框**：默认四边框（上/下/左/右都有线） | `solve_ticks.py` 的 `frame_edges` | Origin 默认即有；缺边用 `ensure_frame_edges()` 补 | `轴框四边` |
| 3 | **数字与英文一律 Times New Roman** | `env.json` 的 `font.family` + `font.id` | `dtext()` 内部 `ensure_font()` 每次校验 | `okit doctor` 的 `font` 项 + `ensure_font` 硬停 |

---

## 1. 刻度朝内

**默认值**：`in`（朝内）。

**例外**：参考图本身是朝外时，按参考图来 —— 但必须在 `ticks.json` 里如实记录
（`direction: "out"`），并在 `profile.json` 的 `assumed.tick_direction` 写同一值。
**不允许"没声明就走 Origin 默认"**，因为 Origin 默认是朝外。

为什么这条要硬性写死：刻度像素很少，方向错了 MAD 只差 2 左右，
人眼在小图上也看不出来。之前六个案例全部朝外、参考全部朝内，
一路判 D1 —— 直到 `qa_compare` 加了这一项才暴露（见 `known-limits.md` 附录 F）。

```bash
python solve_ticks.py REF.png --profile profile.json --out ticks.json
```

```python
op.lt_exec("win -a <Graph>; layer -s 1;")
P.suppress_axis_ticks(op, "xy")            # 唯一能关掉原生刻度的办法
P.draw_ticks(op, ovl, ax, (W_PX, H_PX), "y", (panel["left"], 0), positions,
             tk["length_px"], tk["direction"],
             width_px=tk["spine_px"], env=env, start_offset_px=tk["spine_px"])
```

## 2. 加框（四边框）

**默认值**：四条边都有线（`top/bottom/left/right = true`）。
这是论文图最常见的样式，也是 Origin 新建图层时的默认外观。

**必须量测确认**：Origin 的轴框不是"想开就开、想关就关"——
`showaxes=0`、`layer.frame=0` 全是空操作，轴线一直在画（见 `known-limits.md` 3.2）。
所以：

| 参考图 | 能不能做 | 做法 |
|---|---|---|
| 四边框（默认） | ✅ | Origin 默认即可；`frame_edges` 四边为 true 时不需要任何额外操作 |
| 只有左 + 下（L 形轴） | ⚠️ 部分 | Origin 的框删不掉 → 只能把图层扩到页面外（`make_bare`）再逐条自绘四条线；代价大，**默认不支持**，遇到要先说清楚 |
| 缺某一条边 | ⚠️ 同上 | 缺的那条可以补（`ensure_frame_edges`），多的那条删不掉 |

```python
# 参考图有边、复刻没有 → 补画
P.ensure_frame_edges(op, ovl, ax, (W_PX, H_PX),
                     (panel["left"], panel["top"], panel["right"], panel["bottom"]),
                     edges=tick_json["frame_edges"], width_px=8, env=env)
```

## 3. 数字与英文一律 Times New Roman

**范围**：刻度数字、轴标题、面板标号 `(a)`、图例、标注数字、表格里的英文与数字。
**中文**：按投稿要求（宋体 `SimSun` / 黑体），必须在 `profile.json` 里写明，不套用 Times。

**实现**：所有文字都经 `origin_prims.dtext()` → `_one_text()`，其中第一件事是
`ensure_font(op, env)`：

```python
op.lt_float('font("Times New Roman")')  ==  env.font_id   # 不等就直接 SystemExit
```

为什么要查：`lab.set_int("font", 473)` 在 id 失效时**不报错**，Origin 静默回落成
默认字体（通常是 Arial）。图上只是"字看着不太一样"，MAD 差一点点，很容易一路通过。

**动画侧**：`frame_compose.py` 的表格字体来自配置，必须是
`C:/Windows/Fonts/times.ttf`（斜体下标用 `timesi.ttf`），这也是默认值。

## 三条都不满足时会发生什么（真实教训）

figStat 修复前：刻度 `out/6根/21px` vs 参考 `in/5根/37px`、框是四边框（碰巧对）、
字体 Times（碰巧对）。三项里只错了一项，MAD 2.16 —— 比 D0 阈值只差 0.16，
但整体判 **D1**，看起来"很好"。修完刻度后 MAD 2.09，等级仍是 D1，
差别只有把两张图叠在一起、放大到刻度才看得见。

**结论**：这类"小元素"的规范，靠 MAD 是兜不住的，必须逐项立规矩、逐项验收。
