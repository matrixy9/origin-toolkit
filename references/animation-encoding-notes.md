# 合成与编码笔记（Pillow / imageio-ffmpeg）

环境：`C:/Users/HP/anaconda3/envs/face/python.exe`。

## 1. 节拍（务必两路对齐）

| 项 | 推荐值 |
|---|---|
| 帧映射 | 一帧对应一个时刻（如 0–124 min 共 125 帧） |
| 每帧时长 | 130 ms → fps = 1000/130 = 7.6923 = `100/13` |
| 末尾定格 | 再重复最后一帧 10 次 |
| 总长 | 125 × 0.13 + 10 × 0.13 = **17.55 s** |

ffmpeg 用有理数帧率保证时长精确：

```python
from fractions import Fraction
fr = Fraction(1000, 130)      # 100/13
cmd = [ffmpeg, "-y", "-framerate", "100/13", "-i", "f_%03d.png",
       "-c:v", "libx264", "-preset", "slow", "-crf", "18",
       "-pix_fmt", "yuv420p", "-movflags", "+faststart", out.mp4]
```

**不要用 `-r 25` + 复制帧那套 60 s 方案**，除非用户明确要"每分钟 0.48 s"的慢速版。

## 2. GIF

```python
pal = frames[N//2].quantize(colors=160, method=Image.MEDIANCUT)
q = [im.quantize(palette=pal, dither=Image.NONE) for im in frames]
q[0].save(gif, save_all=True, append_images=q[1:],
          duration=130, loop=0, optimize=True, disposal=2)
```

- 调色板取**中段帧**（数据最丰富时），全片共用，避免色跳。
- `dither=NONE` 体积小；渐变墙面会有轻微色带，照片类内容尤其明显。
- **Pillow `optimize=True` 会把末尾完全相同的重复帧合并进前一帧的 duration**：写完 135 帧，读回只有 125 帧，最后一帧 `duration=1430`。这是正常的，与参考 GIF（PPT 里那张 `image31.gif`）行为一致，不是丢帧。
- 实拍照片压缩很差，实测体积（125 帧、130 ms）：

| 内容 | 宽度 | 体积 |
|---|---|---|
| 纯标注帧 | 600 / 520 / 460 | 14.5 / 10.9 / 8.3 MB |
| 标注 + Origin 图合成 | 900 / 760 | 11.3 / 8.5 MB |
| 纯 Origin 矢量感图 | 1040 | 9.0 MB |

选宽度时以"和 PPT 里原有 GIF 同量级（约 11 MB）"为准。

## 3. MP4

- H.264 `yuv420p` **要求宽高都是偶数**。奇数高度会 Broken pipe，且 ffmpeg stderr 为空，很难定位。先 `crop` 掉 1 px 或设 `macro_block_size=2`。
- `crf 18` 对照片/图表都够用，典型 125 帧 1500 px 合成视频约 7 MB。
- `imageio_ffmpeg.get_ffmpeg_exe()` 取二进制；本机 PATH 里没有 ffmpeg。另一个可用路径：`C:/Users/HP/anaconda3/envs/face/Library/bin/ffmpeg.exe`。
- 校验：`imageio.v2.get_reader(path).get_meta_data()` 看 `fps/duration/size`，`count_frames()` 应等于 `nframes + hold`。

## 4. 版式

### 裁白边

Origin 导出通常带 100–200 px 白边。用末帧算内容 bbox（`<250` 视为非白），加 12 px padding，**全片统一用同一个 crop box**：

```python
arr = np.asarray(Image.open(last).convert("RGB"))
ys, xs = np.where((arr < 250).any(axis=2))
box = (xs.min()-12, ys.min()-12, xs.max()+13, ys.max()+13)
```

不要用逐帧 bbox，画面会抖。

### 表格（自动居中）

所有坐标按**实测字宽**算，改字号不用手调：

```python
WV = max(d.textlength(fmt % v, font=f_big) for ... )   # 最宽的数值
WL = max(rich_width(d, r["label"]) for r in rows)       # 最宽的行标签
SP = WV + 62                                           # 列距
total = T块 + GAP1 + WL + GAP2 + (ncol-1)*SP + WV
X0 = (W - total) / 2
```

- 行基线：`Y[i] = 24 + i*(size+22)`；白条高度 `Y[-1] + size + 28`。字号 41 → 白条约 219 px。
- 列头用层色，数值用深色，`anchor="mt"` 让数值按列居中。
- 单位一律方括号 `[]`：`A_f [m²]`、`H [m]`、`T [min]`、`Time [min]`。
- 上下标：`_{f}` 斜体下标（Times Italic）、`^{2}` 上标，字号约主体的 0.7。
- 时间读数只留一个，放在表格左侧单独一块；**不要在图右下角再放一个**。

### 字体

| 用途 | 路径 |
|---|---|
| 英文正文 / 数字 | `C:/Windows/Fonts/times.ttf` |
| 斜体下标 f | `C:/Windows/Fonts/timesi.ttf` |
| 中文（宋体） | `C:/Windows/Fonts/simsun.ttc`；matplotlib 用 `plt.rcParams["font.family"]="SimSun"` |
| 中文黑体 | `C:/Windows/Fonts/msyh.ttc` |

Times New Roman 在 matplotlib 里注册名可能是 `Times New Roman`；在 PIL 里直接用 ttf 路径最稳。

## 5. 交付校验清单

1. GIF/MP4 帧数、尺寸、`duration`、`loop`。
2. 抽 `0 / 峰值 / 末帧` 拼图检查文字压线、裁切、行列错位。
3. 表格数值与曲线数值一致（尤其列顺序反序）。
4. 末帧与静态原图一致（`restore_final()` 已执行）。
5. 两路视频同时起播是否同步（同一 fps、同一帧映射、同一末尾定格）。
