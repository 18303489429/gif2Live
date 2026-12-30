# gif2live 部署提示词

发给另一台电脑的 AI 工具执行：

```bash
git clone https://github.com/18303489429/gif2Live.git gif2live && cd gif2live
python3 -m venv .venv
.venv/bin/pip install -e ".[gif]"
.venv/bin/gif2live --help
.venv/bin/gif2live anim.gif --pvt
gif2live-pair --manual a.jpg a.mov --pvt
```

Windows 把 `.venv/bin/` 换成 `.venv\Scripts\`。输出在 `anim_live/`：同名 jpg+mov 和 .pvt 包。

传 iPhone：macOS AirDrop .pvt；Windows 把 jpg+mov 打包 zip，在「文件」App 解压后同时选中两个存储到相册。

装成豆包技能（可选）：`scripts/install_skill.sh`。
