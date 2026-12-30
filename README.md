# gif2live

把 GIF 动图（或短视频）转换成苹果实况照片（Live Photo）。

一条命令完成全流程：取静帧 → 转码 → 写入共享资产 ID → 补 `still-image-time` 元数据轨 → 自校验，输出 iPhone 相册能识别的同名图片 + 视频配对，并可生成 `.pvt` 包。

## 环境要求

- macOS / Windows / Linux
- Python 3.10+
- ffmpeg：没有系统 ffmpeg 时自动使用 `imageio-ffmpeg` 自带的二进制

macOS 用 Core Graphics / AVFoundation 写元数据；Windows 与 Linux 没有这两个框架，改用纯 Python 实现（`gif2live/asset_id.py`）写入相同的字节。两种产物的字节布局一致，macOS「照片」与 iPhone 相册都能识别。

## 安装

```bash
uv venv
uv pip install -e ".[gif]"      # 转换能力（pillow + imageio-ffmpeg）
uv pip install -e ".[mcp]"      # 可选：MCP server
uv pip install -e ".[test]"     # 可选：测试
```

## 用法

### 1. GIF / 视频 → 实况照片（`gif2live`）

```bash
gif2live anim.gif                                  # 生成 anim_live/anim.jpg + anim.mov
gif2live anim.gif --format heic --codec hevc --still-time 1.5 --pvt --json
```

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `-o, --output-dir DIR` | `<源文件名>_live/` | 输出目录 |
| `--name NAME` | 源文件名 | 输出文件基名（图片与视频必须同名） |
| `--still-frame N` | `0` | 用第 N 帧做静帧（仅动图） |
| `--still-time SEC` | 无 | 用源中第 SEC 秒做静帧，片段围绕它裁剪 |
| `--format jpeg\|heic` | `jpeg` | 静帧格式；`heic` 是 iPhone 默认 |
| `--codec h264\|hevc` | `h264` | 视频编码；`hevc` 是 iPhone 默认 |
| `--fps N` | 源帧率 | 输出帧率 |
| `--duration SEC` | 最多 3 秒 | 片段长度 |
| `--no-audio` | 补静音音轨 | iPhone 实况照片自带音轨，默认补一条静音轨 |
| `--pvt` | 不生成 | 生成 `.pvt` 包（macOS 照片双击导入） |
| `--no-overwrite` | 覆盖 | 输出已存在时报错 |
| `--json` | 文本 | 以 JSON 输出结果 |

支持 GIF / WebP / APNG 动图，以及 MOV / MP4 / M4V / WebM / MKV / AVI 视频。超过 3 秒的素材会裁到 3 秒并给出提示。

### 2. 给已有的图片 + 视频加元数据（`gif2live-pair`）

```bash
gif2live-pair image_1234.jpg image_1234.mov          # 原地写入元数据
gif2live-pair --still-time 0.0 --manual a.jpg a.mov  # 指定静帧时间
gif2live-pair --check --manual a.jpg a.mov           # 只检查不改文件
gif2live-pair --pvt --manual a.jpg a.mov             # 生成 .pvt 包，不改原文件
```

### 3. MCP server（`gif2live-mcp`）

```bash
gif2live-mcp        # stdio 传输
```

暴露三个工具：`gif_to_live_photo_tool`、`check_live_photo_tool`、`probe_source_tool`。可直接接入 Claude Code、Claude Desktop、Cursor 等 MCP 客户端。

### 4. 豆包工作 Skill

`skill/gif2live/` 是一个可直接使用的 Skill：把该文件夹添加为豆包工作的技能，或执行

```bash
scripts/install_skill.sh [目标 .user_skills 目录]
```

之后在对话里说「把这个 GIF 转成实况照片」即可触发。

## Python API

```python
from gif2live.convert import gif_to_live_photo, check_live_photo

result = gif_to_live_photo(
    "anim.gif",
    "out/",
    still_frame=0,
    still_time=None,
    image_format="jpeg",   # 或 "heic"
    video_codec="h264",    # 或 "hevc"
    fps=None,
    duration=None,
    audio=True,
    pvt=True,
)
print(result.image_path, result.video_path, result.asset_id, result.still_time)

report = check_live_photo(result.image_path, result.video_path)
print(report["is_live_photo"], report["has_still_image_time_track"], report["issues"])
```

底层能力：

- `gif2live.pair.make_live_photo(image, video, asset_id=None, still_time=None)`：给图片 + 视频写入实况照片元数据
- `gif2live.pair.save_live_photo_pair_as_pvt(...)`：打包 `.pvt`
- `gif2live.still_image_time.add_still_image_time_track(video, still_time=None)` / `has_still_image_time_track(video)` / `still_image_time(video)`：纯 Python 改写 QuickTime 盒体，不重编码音视频
- `gif2live.asset_id.add_asset_id_to_image_file_pure(image, asset_id)` / `add_asset_id_to_video_file_pure(video, asset_id)`：不依赖系统框架写资产 ID，Windows / Linux 走这条路径；在 macOS 上设环境变量 `GIF2LIVE_PURE_PYTHON=1` 可强制使用（用于校验纯 Python 产物）

## 工作原理

iOS 认一张实况照片需要三样东西：

1. 图片的 MakerNote `0x0011`（tag `"17"`）和视频的 `com.apple.quicktime.content.identifier` 存**同一个**资产 ID（UUID）；
2. 视频里有 `com.apple.quicktime.still-image-time` 计时元数据轨，标出静帧对应影片的哪一帧；
3. 该元数据轨通过 `tref cdsc` 指向视频轨。

缺第 2、3 条时，iOS 会把这一对当成「一张静态照片 + 一段独立视频」，微信等应用也认不出实况照片。`gif2live` 会自动补齐这条轨（视频已有该轨时保持不变，重复执行幂等）。

导入 iPhone 时，**直接 AirDrop `.pvt` 包**，相册会识别为实况照片；在 macOS 上也可以双击 `.pvt` 导入「照片」。分开 AirDrop 同名的 `jpg` + `mov` 不会被 iOS 自动配对（iOS 会当成两个独立项目）。

## 限制

- HEIC 静帧（`--format heic`）依赖 Core Graphics，仅 macOS 可用；Windows / Linux 上请用默认的 JPEG。
- 生成的实况照片可能无法用作实况壁纸。
- 微信对实况照片有版本与灰度门槛（iOS 8.0.61+），并且可能不接受第三方生成的实况照片。
- `gif2live-pair` 会原地修改图片和视频文件（视频的 XMP 元数据会丢失），操作前请备份。

## 作者

WXJ

## 许可

MIT License，见 [LICENSE](LICENSE)。
