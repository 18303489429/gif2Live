---
name: gif2live
description: 把 GIF 动图（或短视频）转换成苹果实况照片（Live Photo）。自动取帧、转码、写入资产 ID 与 still-image-time 元数据轨，输出可直接导入 iPhone 相册的 jpg/heic + mov 配对，并生成 .pvt 包。当用户要把 GIF、动图、短视频做成实况照片、动态照片、Live Photo，或要检查一组图片+视频是否为有效实况照片时使用。
---

# GIF → 实况照片（Live Photo）

把一个 GIF/动图/短视频转换成 iPhone 相册能识别的实况照片。转换在本机完成，依赖项目 `gif2live` 的虚拟环境（macOS 用系统框架写元数据，Windows / Linux 自动改用纯 Python 实现；HEIC 静帧仅 macOS 可用）。

## 快速开始

```bash
scripts/gif2live.sh /path/to/anim.gif --pvt
```

脚本路径相对于本技能目录。默认在源文件同级生成 `anim_live/`，内含同名的 `anim.jpg` + `anim.mov`（同名是实况照片配对的硬性要求）以及 `anim.pvt` 包。

**始终带上 `--pvt`**：用户要的成品通常就是 `.pvt`（macOS 双击导入「照片」）。只有用户明确说不需要 .pvt 时才省略这个参数。

需要结构化结果时加 `--json`，输出含 `asset_id`、`still_time`、`image_path`、`video_path`、`pvt_path`、`warnings`。

**视频源**默认取第 0 秒做静帧、截取前 3 秒。想让静帧落在片段中间（iOS 播放时前后都有动态），加 `--still-time 1.5`，或按用户指定的时间点传值。

## 可选参数

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `-o, --output-dir DIR` | `<源文件名>_live/` | 输出目录 |
| `--name NAME` | 源文件名 | 输出文件基名（图片与视频保持同名） |
| `--still-frame N` | `0` | 用第 N 帧做静帧（仅动图） |
| `--still-time SEC` | 无 | 用源中第 SEC 秒做静帧，片段会围绕它裁剪 |
| `--format jpeg\|heic` | `jpeg` | 静帧格式；`heic` 是 iPhone 默认 |
| `--codec h264\|hevc` | `h264` | 视频编码；`hevc` 是 iPhone 默认 |
| `--fps N` | 源帧率 | 输出帧率 |
| `--duration SEC` | 最多 3 秒 | 片段长度；实况照片建议 1.5–3 秒 |
| `--no-audio` | 加静音音轨 | iPhone 实况照片自带音轨，默认补一条静音轨 |
| `--pvt` | 技能约定默认加 | 生成 `.pvt` 包（macOS 照片双击导入） |
| `--no-overwrite` | 覆盖 | 输出已存在时报错而不是覆盖 |
| `--json` | 文本 | 以 JSON 输出结果 |

动图超过 3 秒会裁到 3 秒并给出提示；想要更长片段就显式传 `--duration`。

## 交付给用户

转换完成后说明三件事：

1. **`.pvt` 包**：直接隔空投送到 iPhone，相册会识别为实况照片；也可以在 macOS 上双击导入「照片」，再通过 iCloud 同步。
2. **不要分开传两个文件**：AirDrop 同时选中 `xxx.jpg` 与 `xxx.mov` 发到 iPhone 不会被相册自动配对（iOS 当成两个独立项目），只发其中一个更只会变成普通照片。要发就发 `.pvt`。
3. **在 iPhone 上确认**：打开照片，长按应出现动态播放，左上角显示「实况」。

## 校验

```bash
scripts/gif2live.sh --help                     # 确认环境可用
scripts/gif2live.sh /path/to/anim.gif --json   # 返回值里 is_live_photo 逻辑见下
```

`--json` 的 `warnings` 非空时把内容转述给用户。检查已有配对是否有效：

```bash
"$GIF2LIVE_HOME/.venv/bin/python" -c "import json,sys; from gif2live.convert import check_live_photo; print(json.dumps(check_live_photo(sys.argv[1], sys.argv[2]), ensure_ascii=False))" 图片 视频
```

## 排错

iPhone 相册不显示「实况」、微信发不出去、格式选择（HEIC/HEVC 还是 JPEG/H.264）、导入方式等，见 [references/live-photo-format.md](references/live-photo-format.md)。遇到问题先读它，不要直接猜。
