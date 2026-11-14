# originpro / LabTalk 实测笔记

> 全部来自 Windows + Origin 2024 环境下的实测，凡"静默失败"的写法都验证过单元格回读不变。
> 环境：`C:/Users/HP/.workbuddy/binaries/python/envs/origin/Scripts/python.exe`（注意是 `Scripts/`，根目录没有 python.exe）。该环境**没有 numpy、没有 PIL**。

## 1. 启动与收尾

```python
import originpro as op
op.set_show(False)
op.open(work_copy)          # 永远在副本上操作
gp = op.find_graph("Graph2")
...
op.exit()                  # 必须调用
```

- 进程名 **`Origin64.exe`**。运行前 `taskkill //IM Origin64.exe //F` 并等约 8 s。
- 不调用 `op.exit()` 会残留多个 Origin 进程，下一次 `op.open` 可能直接挂起（表现为 SIGTERM、无任何 stdout）。
- 脚本用 `python -u` 跑，确保 print 实时输出，便于判断卡在哪一步。
- `op.open()` 后默认活动窗口可能是工作簿；做对象枚举前 `win -a <GraphName>;`。

## 2. 页面 / 工作表 / 图层 API

| 目的 | 正确写法 | 错误写法 |
|---|---|---|
| 枚举页面 | `op.pages("w")` / `op.pages("g")` | `op.pages()` 里读 `pb.type`（WBook 无此属性） |
| 找表 | `op.find_sheet("w", "Book1")` 用**短名** | 用 long name（返回 None） |
| 行列数 | `ws.shape` → `(nrows, ncols)` | `ws.nrows` |
| 读整列 | `ws.to_list(col_index)`（**必须传列号**） | `ws.to_list()` |
| 读单元格 | `ws.cell(r, c)` → **str** | 直接 `round()` |
| 列标签 | `ws.get_label("L"/"U"/"C", j)` | — |
| 枚举绘图 | `gp[0].plot_list()` → `GPlot.name` | `doc -e D` 在活动窗口是工作簿时返回 0 |
| 读文字 | `o.GetStrProp("text")` | `o.text`（常返回 None） |
| 写文字 | `o.SetText(txt)` | `op.set_lt_str("sx", txt)` —— 含反斜杠会吞引号，导致 LabTalk 语句未闭合，之后枚举为空、目标文本被清空 |
| 读 LabTalk 变量 | `op.get_lt_str("x.text")` / `$(...)` 多数返回空 | `op.get_lt_var`（**不存在**） |

`originpro` 没有 `oapp` / 原始 COM 句柄；没有 `get_lt_var`。只有 `get_lt_str`、`set_lt_str`、`set_lt_var`、`lt_exec`。

## 3. 写数据（本 skill 的核心）

### 唯一可靠的两种方式

```python
# 整列：NaN → Origin 的 missing "--"
ws.from_list(col, [v if i <= m else float("nan") for i, v in enumerate(orig)])

# 单格
op.lt_exec("win -a Book1;")
op.lt_exec("cell(13,2) = 0/0;")     # 该格变 '--'
```

NaN 写进去后 `ws.cell(r, c)` 回读为字符串 `'--'`。折线在 missing 处**干净断开**，不会掉到轴底，也不会补零。这是逐帧"曲线长起来"的关键。

### 静默失败的写法（不要再用）

```
col(2)[40:125] = 0;
range rr = [Book1]1!2; rr[40:125] = 0;
col(2)[40:125] = 0/0;
```
这些都不报错，但回读单元格数值完全没变。`lt_exec` 返回成功不等于语句执行了 —— **改完必须回读验证**。

### `wks.nrows`

`wks.nrows = 60` 确实能把曲线截到 60 min，且三维框架/墙体不受影响。但它有两个致命限制：

1. 只能减不能加：减掉的原始行回不来，动画需要帧数递增，无法恢复。
2. 会把该工作表**所有列**一起截断（墙体、标签列、449 行的杂数据都会没）。

逐帧动画一律用 NaN 方案。仅在"只做一张静态截断图"时才可用 nrows。

### 三维框架 / 墙体

3D waterfall 的浅蓝灰三面墙是**图层框架**，不是数据绘图；`plot_list()` 里看不到。裁白边用 PIL 而不是改数据。

## 4. 图形对象

- 枚举：`op.lt_exec('obj$ = "";'); op.lt_exec('doc -e G { obj$ = obj$ + "%B" + "|"; };')`，再 `op.get_lt_str("obj").split("|")`。清空缓冲区用 `lt_exec('obj$ = "";')`，不要用 `set_lt_str`。
- 多图层：`page.active = i+1;`（1 基），对象只在各自图层可见：`gp[8].obj.GraphObjects("Text42")`。
- 按时刻显隐：`SetText(原文 if m >= t else "")`。原文可能是动态引用如 `\c1(79)`，直接原样写回即可。
- 峰值数字有两种来源：数据标签（挂在辅助线 plot 上，数据清零就消失）和静态文本对象（必须自己 SetText）。**先用 `probe_opju.py` 分清**，否则 t=0 时会有一串悬空数字。
- 辅助线隐藏：把该组**全部列**写 0。只把 Y 列清零，线仍在（实测）。
- 保存前让图窗口处于活动状态（`win -a FigR3;`），否则 `doc -e G` 枚举不到对象，甚至可能把文本清空。

## 5. 导出帧

```python
gp.save_fig(path, type="png", replace=True, width=1500)
```

- 1500 px 宽约 **1.6–1.8 s/帧**；2400 px 约 7 s/帧。125 帧 @1500 ≈ 222 s。
- `width` 只给宽度，高度按图页比例自动。
- 中文路径 OK（Origin 内部导出，不经过 cv2）。
- 导出会触发重绘，所以改完数据不需要额外 refresh。
- **渲染帧保持无文字**：时间、数值表格一律留到合成阶段叠加，这样同一批帧能复用于多种版式。

## 6. 数据列顺序陷阱

图上从上到下 L1…L4，**不等于**工作表列顺序。实测 `Book1` 的 B/D/F/H 分别对应 **L4/L3/L2/L1**。核对办法：比较各列最大值与已知峰值（0.6294@31 是 L1、0.4049@49 是 L2、0.1830@76 是 L3、0.3546@79 是 L4）。表格读数必须按标签重排，否则 L1 会显示成 L4 的数。

## 7. 常用数值（本机）

- `OCOLOR = 0x01BBGGRR`：`#7F7F7F`=25131903、`#C1440E`=17712321、`#B0486E`=24004784、`#1F7F81`=25263903、`#3D7D33`=20151613。
- `face` 解释器：`C:/Users/HP/anaconda3/envs/face/python.exe`（3.10.18，numpy 1.26 / opencv 4.12 / Pillow / matplotlib 3.10.3 / scipy）。
- 含中文路径写图只用 `PIL.Image.save`；`cv2.imwrite` / `cv2.imread` 都静默失败。
- bash 工具 PATH 损坏，命令前加 `export PATH="/usr/bin:/bin:/mingw64/bin:$PATH";`。
