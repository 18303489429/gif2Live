# gif2live 新电脑部署提示词

把下面「提示词正文」整段发给另一台电脑上的 AI 工具（豆包工作 / Claude Code / Cursor 等），它会完成拉取、安装、验证。需要先把 `<仓库地址>` 换成你的实际仓库地址。

---

## 提示词正文

请在这台电脑上部署 **gif2live** —— 一个把 GIF 动图或短视频转换成苹果实况照片（Live Photo）的命令行工具。完成后请验证它可用，并告诉我怎么用。

### 1. 拉取仓库

```bash
git clone <仓库地址> gif2live
cd gif2live
```

### 2. 创建环境并安装

需要 Python 3.10+，安装过程需要联网（pip 要下载依赖和构建后端 flit_core）。

```bash
# macOS / Linux
python3 -m venv .venv
.venv/bin/pip install -e ".[gif]"
```

```powershell
# Windows PowerShell
python -m venv .venv
.venv\Scripts\pip install -e ".[gif]"
```

macOS 会额外安装 Core Graphics / AVFoundation 相关依赖；Windows 与 Linux 只装纯 Python 依赖（piexif、pillow、imageio-ffmpeg、click），因为这些系统用纯 Python 写实况照片元数据。不需要单独装 ffmpeg，`imageio-ffmpeg` 自带二进制。

### 3. 验证

```bash
# macOS / Linux
.venv/bin/gif2live --help
.venv/bin/python -m pytest tests/ -q      # 可选，应为 40 passed
```

```powershell
# Windows PowerShell
.venv\Scripts\gif2live --help
.venv\Scripts\python -m pytest tests\ -q
```

### 4. 使用

```bash
gif2live anim.gif --pvt                      # GIF → 实况照片 + .pvt 包
gif2live video.mp4 --still-time 1.5 --pvt    # 视频 → 实况照片，静帧取 1.5 秒处
gif2live-pair --manual a.jpg a.mov --pvt     # 给已有的图片 + 视频加实况元数据
```

输出目录默认是源文件同级的 `<源文件名>_live/`，内含同名的 `jpg` + `mov`（同名是实况照片配对的硬性要求）和 `pvt` 包。Windows 上把 `gif2live` 换成 `.venv\Scripts\gif2live`。常用参数：`--still-time 秒`、`--name 输出基名`、`-o 输出目录`、`--json`。

### 5. 装成豆包工作的技能（可选）

技能在仓库内的 `skill/gif2live/`，脚本是 bash。

**macOS / Linux**：

```bash
scripts/install_skill.sh
```

它会把技能复制到豆包工作的 `.user_skills` 目录，并写入 `.gif2live_home` 记录项目路径。目标目录不在默认位置时传入路径：`scripts/install_skill.sh "/path/to/.user_skills"`。

**Windows**（手动）：

1. 把 `skill/gif2live` 整个文件夹复制到豆包工作的 `.user_skills` 目录
2. 在复制出来的 `gif2live` 目录里新建文件 `.gif2live_home`，内容写项目的**绝对路径**，一行，例如 `C:\tools\gif2live`
3. 技能脚本是 bash，Windows 上需要 Git Bash 才能运行

装好后，在对话里说「把这个 GIF 转成实况照片」即可触发。

### 6. 把成品传给 iPhone

- **macOS**：直接 AirDrop `.pvt` 包到 iPhone，相册会识别为实况照片；也可以双击 `.pvt` 导入「照片」。
- **Windows**：把同名的 `xxx.jpg` 和 `xxx.mov` 一起上传到 iCloud 照片（icloud.com 网页版或 iCloud for Windows），iPhone 同步后识别为实况照片。不要用 iTunes / Apple Devices 有线同步（会重写元数据），也不要用微信、QQ 传（会被当成两个独立文件）。

### 已知限制

- HEIC 静帧（`--format heic`）需要 Core Graphics，仅 macOS 可用；Windows / Linux 用默认的 JPEG + H.264 即可。
- 微信对实况照片有版本与灰度门槛，且可能不接受第三方生成的实况照片。
- 生成的实况照片可能无法用作实况壁纸。

### 完成后请告诉我

1. `gif2live --help` 是否正常输出
2. 项目的绝对路径
3. 技能是否安装成功（如果装了）
4. 用一个测试 GIF 实际转换一次的结果（输出文件路径、是否生成了 `.pvt`）

---

## 附：手动部署（不用 AI 工具）

```bash
git clone <仓库地址> gif2live && cd gif2live
python3 -m venv .venv
.venv/bin/pip install -e ".[gif]"
.venv/bin/gif2live --help
.venv/bin/gif2live anim.gif --pvt
```

Windows 把 `.venv/bin/` 换成 `.venv\Scripts\`。
