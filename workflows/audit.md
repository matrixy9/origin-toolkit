> 本文件是 `origin-toolkit` 的**审计**工作流：只评不改。入口见 `../SKILL.md`。

# 只评不改

适用场景：

- 别人给了你一个复刻结果，要你判断"这算合格吗"
- 自己的 `.opju` 想动图化，先看缺什么
- 准备发布/送审前，想知道"现在这个水平值不值得发"

## 一、评一张复刻图

```bash
cd scripts
python qa_compare.py <profile.json> <产物.png>
python certify.py <profile.json> <产物.png> --ref <参考图.png> --scorecard sc.json
```

`certify.py` 会在三处设锁，**不要绕过**：

1. 产物来源不可验证（没有 `.opju` + `.pdf` 同目录）→ 封顶 D2
2. 素材是从参考图上裁下来的（`profile.assumed.assets[].crop_box`）→ 封顶 D2
3. 文件名/PNG 元数据命中 matplotlib D3 特征 → 永远不给 D0/D1

报告里必须逐项列出：页面尺寸、背景色、主色、面板矩形、每个文字块的 bbox 与字号、
线宽/线高、MAD、差异 >40 的占比。**任何一项说不出数值 = 这次审计不算完成。**

## 二、评一个 `.opju` 能不能动图化

```bash
python opju_probe.py <file.opju> --out probe.json
python check_animatable.py probe.json
```

输出三类：

- `ok`：满足全部契约，可以直接 `frame_render.py`
- `warn`：能渲但会失真（例如文字是数据标签而不是独立对象 → 数据清零后数字消失）
- `block`：必须先在 Origin 里改造这个 opju（缺标记点表、缺引线表、列名是保留字）

`block` 状态下不要"先渲两帧看看"——出来的帧会在中途出现悬空数字或曲线跳变。

## 三、评一个动画产物

```bash
python anim_grade.py cfg.json
```

它会读回 GIF/MP4 的实际帧数、尺寸、时长、循环标志、末帧与静态图的 MAD、
表格数值与 `series.json` 的一致性，给出 A0/A1/A2 并写 `anim_scorecard.json`。

## 四、写审计报告的固定格式

```
结论：<能 / 有条件能 / 不能>，<等级>
证据：
  - <项>：<实测值> vs <参考值>（<判定>）
缺口：
  - <缺什么> → <补它的具体动作>
不建议：
  - <哪些说法不能对外承诺>
```

最后一条最重要：审计的价值一半在于**拦住不该做的承诺**。
例如"像素级完美复刻"在真实论文图上从未达成过，任何报告都不该这么写。
