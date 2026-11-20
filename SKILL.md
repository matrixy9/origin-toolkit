---
name: origin-toolkit
description: 在 Windows 上用 originpro/LabTalk 操作 Origin：能把一张论文里的静态 2D 图复刻成可编辑的 .opju 工程并给出 D0–D3 分级认证，也能把已有的 .opju 逐帧导出成 GIF/MP4 动图（曲线生长、标记点沿曲线移动、峰值标注延时出现、双路画面拼接、顶部叠加数据表）。当用户说"复刻这张图""做成 Origin 工程""把这篇文章的图改一改""把 Origin 图做成动图/视频""让曲线长起来""标点随时间动""两路视频对齐""图上加数据表格"时使用。环境不匹配、Origin 未装或未标定时会显式拒绝并给出可照做的修复步骤，不会静默出一个"看起来对"的结果。
---

# Origin Toolkit

一个技能，三条路。**先判断输入是什么，再动手**——走错路会白干一天。

| 输入 | 走哪条 | 产物 | 验收 |
|---|---|---|---|
| 一张**参考图**（像素）+ 数据 | 路由 A · 复刻 | 可编辑 `.opju` | `D0–D3` |
| 一个**已有的 `.opju`** | 路由 B · 动画 | 逐帧 PNG → GIF/MP4 | `A0–A2` |
| 只想评、不想改 | 路由 C · 审计 | 缺口清单 | — |

两者可以串联：**参考图 →(A) `.opju` →(B) 动图**。串联前必须先过
`check_animatable.py`，否则动画一定卡在"哪个表是标记点"上。

```
           ┌── A 复刻 ──▶ .opju ──┬──▶ 静态图（论文用）
参考图 ────┤                      └── B 动画 ──▶ GIF / MP4（汇报用）
           └── C 审计 ──▶ 缺口清单
```

## 第 0 步：任何操作之前，先体检

```bash
python scripts/okit.py doctor      # 2 秒，不启动 Origin
python scripts/okit.py probe       # 10 秒，需要 Origin：现场测 14 条行为
python scripts/okit.py demo        # 1 分钟：造图→探→渲→合→评，验证整条链路
```

`doctor` 之外那两条是新机器/新版本必做：`probe` 把"文档里的结论是否还成立"当场测一遍
（结果写 `references/origin-truths.md`），`demo` 证明渲染与合成真的能跑通。

它会报五件事，**有一项红就先修，不要往下走**：

1. Origin 是否安装、版本、能否启动（进程名 `Origin64.exe`）
2. `originpro` 是否可导入、版本
3. 依赖：numpy / pandas / Pillow / imageio-ffmpeg
4. 字体：Times New Roman 是否在、指纹是否和标定一致
5. `scripts/env.json` 是否存在、是否过期（**跨机器或系统更新过字体 = 过期**）
6. `imageio-ffmpeg` 是否可用（只影响 MP4；GIF 只要有 Pillow）
7. Origin 安装版本是否在"已验证"列表里（不在就标 warn，不阻止运行）

首次使用（每台机器一次，约 5 分钟）：

```bash
cd scripts
python probe_capability.py     # 约 3 min，需要 Origin → caps.json
python calibrate.py            # 约 2 min，需要 Origin → env.json
```

**为什么必须标定**：字号在 Origin 里是量化的（11.0/11.2 都渲染成 79 px 高，
11.5 变 85 px），字宽、墨迹偏移、页面量化步长都是机器相关量。标定就是把
这些量测出来写进 `env.json`；没有它，后面的反解全靠猜。

## 路由 A · 复刻（参考图 → `.opju`）

四步，顺序不能换：

| 步 | 干什么 | 脚本 |
|---|---|---|
| 1 量 | 参考图 → 量测画像（面板矩形、轴范围、字号、刻度几何、配色、纹理） | `inspect_ref.py`、`solve_axis_range.py`、`solve_font_size.py`、`solve_ticks.py`、`check_profile.py` |
| 2 建 | 按画像在 Origin 里重建（曲线、色带、文字、位图、多面板、双 Y 轴）；**刻度线必须自绘** | `origin_prims.py`、`figkit.py`，一个 `build_*.py` |
| 3 验 | 逐像素比对，输出逐项判定 | `qa_compare.py` |
| 4 认证 | 打分 + 三道硬锁（防自己刷分） | `certify.py` |

**红线：脚本里不许出现手写几何常数**（600、473、0.96 这类）。所有量必须来自
`env.json` / `caps.json` / `profile.json` / `axis.json`。看到字面量就是缺陷。

细节、模板、踩坑全表 → `workflows/replicate.md`（305 行，动手前读完）。

## 路由 B · 动画（`.opju` → GIF/MP4）

四步：

| 步 | 干什么 | 脚本 |
|---|---|---|
| 1 探 | 把 `.opju` 的结构 dump 成 JSON（页面 / 表的列标签 / plot 名 / 图对象文本与位置 / 轴标题） | `opju_probe.py` |
| 2 配 | 写一份 config：哪些列要截断、哪些是标记点轨迹、哪些是延时出现的引线/文字、节拍与尺寸 | 复制 `examples/animation_config.example.json` |
| 3 渲 | 逐帧改工作表数据 → `save_fig` 导出 PNG | `frame_render.py`（需要 Origin） |
| 4 合 | 单/双路帧 + 顶部数据表 → GIF + MP4 | `frame_compose.py`（不需要 Origin） |

核心理念：**帧里不带任何文字**。时间、数值、表格一律留到第 4 步叠加，
这样同一批帧能复用于多种版式（中文/英文、要不要表、要不要时间）。

三步硬约束（照抄，别优化）：

- 截断曲线只能写 **NaN**（Origin 显示 `--`，线干净断开）；写 0 会掉到轴底拉出斜线
- 隐藏一条辅助线必须把该组**全部列**写 0，只写 Y 列无效
- `col(2)[40:125]=0`、`range rr=[Book1]1!2; rr[40:125]=0` **静默失败**：
  不报错、回读不变。只有 `from_list()` 和单格 `cell()` 生效，**改完必须回读**

细节、GIF/MP4 参数、双路合成、表格排版 → `workflows/animate.md`。

## 路由 C · 审计

只回答三个问题，不改文件：这张图现在能不能做到？缺什么？做到什么程度值得发？
用 `certify.py --audit <scorecard>`、`check_animatable.py <probe.json>`。

## 图形硬规范（三条，违反即 D2）

所有产物都必须满足，细则见 `references/figure-spec.md`：

| # | 规范 | 验收项 |
|---|---|---|
| 1 | **刻度朝内**（参考图朝外时按参考，但必须显式声明） | `刻度线(左轴)` / `刻度线(下轴)` |
| 2 | **加框**：默认四边框（上/下/左/右都有线；参考是 L 形轴要先说明做不了） | `轴框四边` |
| 3 | **数字与英文一律 Times New Roman**（中文按投稿：宋体/黑体） | `okit doctor` 的 font 项 + `ensure_font` 硬停 |

这三条以前只"存在于代码里"，没写进规范，结果刻度画反了六个月没人发现
（刻度像素太少，MAD 只差 2，验收里又没这一项）。现在三项都有独立验收项，
其中任意一项 DIFF 就不会给 D0/D1。

## 分数怎么读

复刻（`certify.py`）：`D0` 像素级 / `D1` 结构级 / `D2` 布局级 / `D3` 仅方法。
三道硬锁：来源不可验证封顶 D2、素材是从参考图裁的封顶 D2、D3 永远不能拿 D0/D1。

动画（`anim_grade.py`）：`A0` 帧数时长精确 + 末帧与静态图 MAD≤2 + 表格数值逐帧一致 +
双路同步 / `A1` 帧数尺寸正确、末帧 MAD≤10、无压字裁切 / `A2` 只是"能播"。

**凡是分数，都要能指向具体文件里的具体数值。** 说不出数值的"看起来对"不算通过。

## 环境与边界（先看清，别硬扛）

| 项 | 事实 |
|---|---|
| 操作系统 | **只有 Windows**。Origin 没有 macOS/Linux 版；其他系统上 `doctor` 会早退并说明 |
| Origin | 必须已安装且授权（商业许可）；`originpro` 随 Origin 提供 |
| 已验证版本 | Origin 2026b（本技能作者机器）、Origin 2024（动画工作流来源机器） |
| 其他版本 | 不保证。靠 `capability.py` 的探针现场测，测不出来就报"未知"并降级 |
| 标定 | 每台机器一次；换机器、换 Origin 版本、系统更新过字体 = 过期 |
| 素材 | 技能包内**不含**任何论文图或他人素材，`examples/` 全是合成数据 |

## 不许做的事

1. **不许用版本号推断行为**。`if version >= "2024"` 一律改成探针。
2. **不许宣称没测过的能力**。代码支持 ≠ 验证过（散点形状、虚线相位、右 Y 轴目前属"未测量"）。
3. **不许把失败包装成通过**。缺素材、缺能力、尺寸差 1 px，都要写进分数和报告。
4. **不许跳过 `check_animatable` 直接渲帧**。它会告诉你缺哪张表、哪几列。

## 文档地图

| 文件 | 内容 |
|---|---|
| `workflows/replicate.md` | 复刻全流程（量测→构建→验收），含模板代码与 9 类坑 |
| `workflows/animate.md` | 动画全流程（探测→配置→渲染→合成→验收） |
| `workflows/audit.md` | 只评不改的用法 |
| `references/origin-truths.md` | **Origin API 事实总表**（14 条，按版本分栏，冲突项标来源；由 `probe_truths.py` 生成） |
| `README.md` | 对外介绍：能做到什么、做不到什么、装法与 5 分钟上手 |
| `references/capability-matrix.md` | 能力矩阵：哪些能做、哪些是静默失败 |
| `references/known-limits.md` | 已知极限与踩坑全表（1000+ 行） |
| `references/grading.md` | D0–D3 判据与算法 |
| `references/profile-schema.md` | `profile.json` 字段定义 |
| `references/implementation.md` | 脚本架构与数据流 |
| `references/animation-originpro-notes.md` | 动画侧的 COM/LabTalk 实测（2024 版原稿） |
| `references/animation-encoding-notes.md` | GIF/MP4 编码、调色板、字体、版式 |
| `references/animation-worked-example.md` | 真实案例复盘（四层瀑布 + 双路同步） |
