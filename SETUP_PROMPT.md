# gif2live 新电脑部署提示词

把下面整段发给另一台电脑上的 AI 工具（豆包工作 / Claude Code / Cursor 等），它会完成拉取、安装并验证可用。

---

## 提示词正文

请在这台电脑上部署 **gif2live** —— 把 GIF 动图或短视频转换成苹果实况照片（Live Photo）的命令行工具。

### 1. 拉取

```bash
git clone https://github.com/18303489429/gif2Live.git gif2live
cd gif2live
```

### 2. 安装

需要 Python 3.10+ 和网络。

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[gif]"
```

Windows PowerShell：

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[gif]"
```

不需要单独装 ffmpeg，依赖里自带。

### 3. 验证可用

```bash
.venv/bin/gif2live --help
```

Windows 用 `.venv\Scripts\gif2live --help`。有输出就装好了。

### 4. 使用

```bash
gif2live anim.gif --pvt                      # GIF → 实况照片 + .pvt 包
gif2live video.mp4 --still-time 1.5 --pvt    # 视频 → 实况照片
gif2live-pair --manual a.jpg a.mov --pvt     # 给已有图片 + 视频加元数据
```

输出在源文件同级的 `<源文件名>_live/`，内含同名 `jpg` + `mov` 和 `pvt` 包。Windows 把 `gif2live` 换成 `.venv\Scripts\gif2live`。

HEIC 静帧（`--format heic`）仅 macOS 可用，其它系统用默认的 JPEG 即可。

### 5. 装成豆包工作的技能（可选）

技能在仓库内 `skill/gif2live/`。

- **macOS / Linux**：`scripts/install_skill.sh`
- **Windows**：把 `skill/gif2live` 复制到豆包工作的 `.user_skills` 目录，并在其中新建 `.gif2live_home` 文件，内容写项目绝对路径（技能脚本是 bash，需 Git Bash）

装好后说「把这个 GIF 转成实况照片」即可触发。

### 6. 传给 iPhone

- **macOS**：AirDrop `.pvt` 包，或双击导入「照片」。
- **Windows**：把同名的 `jpg` + `mov` 打包成 zip 传到 iPhone（iCloud Drive、邮件或网盘都行），在「文件」App 里解压，**同时选中**这两个文件 → 长按 → 共享 → 存储图像，相册会按相同的资产 ID 配对成实况照片。

  不要分别存储两个文件，也不要用 iTunes / Apple Devices 有线同步（会重写元数据）。

---

## 附：手动部署

```bash
git clone https://github.com/18303489429/gif2Live.git gif2live && cd gif2live
python3 -m venv .venv && .venv/bin/pip install -e ".[gif]"
.venv/bin/gif2live anim.gif --pvt
```
