# 实况照片（Live Photo）格式与排错

## 一张实况照片由什么组成

一个 Live Photo 是**同名的两个文件**：

| 文件 | 内容 |
| --- | --- |
| `xxx.HEIC` / `xxx.JPG` | 静帧照片，EXIF MakerNote `0x0011`（tag `"17"`）里存资产 ID（UUID） |
| `xxx.MOV` | 1.5–3 秒的 QuickTime 影片，QuickTime 元数据 `com.apple.quicktime.content.identifier` 存**同一个**资产 ID |

配对的三个必要条件：

1. 两个文件同名（仅扩展名不同）。
2. 图片与视频的资产 ID 完全一致。
3. 视频里有 `com.apple.quicktime.still-image-time` **计时元数据轨**（timed metadata track）：`handler` 为 `meta`、样本描述为 `mebx`、`keys` 表里有 3 个 `mdta` 键（still-image-time、live-photo-still-image-transform、…-reference-dimensions）、样本是 105 字节的 3 个 item（`0xFF`、3×3 变换矩阵、视频宽高）、`elst` 用空编辑把样本定位到静帧时间，并通过 `tref cdsc` 指向视频轨。

第 3 条是 iOS 识别实况照片的关键：缺少它，iOS 会把这一对当成「一张静态照片 + 一段独立视频」。本项目在 `gif2live/still_image_time.py` 里补齐了第 3 条（纯 Python 改写 MP4 盒体，不重编码音视频）。

这一轨必须与 iPhone 录制的结构逐项对齐，`Photos` 才会接受整个 `.pvt` 包：键表少于 3 个键、样本缺少变换矩阵或参考尺寸、样本偏移（`stco`）指不到真实样本、样本落在额外的 `mdat` 里，都会被判为「文件格式无法识别」而整包拒收。

## 格式选择

| 组合 | 说明 |
| --- | --- |
| JPEG + H.264（默认） | iPhone「兼容性最佳」模式就是这个组合，识别最稳 |
| HEIC + HEVC | iPhone 默认（高效率）格式，体积更小，需要 `--format heic --codec hevc` |

视频统一用 yuv420p、`hvc1` tag（HEVC 时）、H.264 High profile，附带一条静音 AAC 音轨（iPhone 录的实况照片总有音轨）。

## 导入 iPhone 的三种方式

1. **AirDrop `.pvt` 包**（推荐）：直接把 `xxx.pvt` 隔空投送到 iPhone，相册会识别为实况照片。
2. **Mac 照片导入**：双击 `.pvt` 导入「照片」，再通过 iCloud 同步到 iPhone。
3. **AirDrop 两个文件**（不可用）：同时选中 `xxx.jpg` 和 `xxx.mov` 发到 iPhone **不会**被相册自动配对，iOS 把 AirDrop 收到的文件当成两个独立项目。网盘、微信传文件同理，还容易只传到一个或被压缩。

## 常见问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 相册里是静态照片，没有「实况」标记 | 分开 AirDrop 了 jpg + mov，或只传了一个文件 | 直接 AirDrop `.pvt` 包 |
| 相册显示实况，但长按不动 | 视频缺 `still-image-time` 轨 | 用本项目的 `gif2live` 重新生成（自带补轨） |
| 播放时画面静止在首帧 | 静帧时间设在片段开头 | 加 `--still-time 1.5` 让静帧落在片段中间 |
| 动图很长，播放只有一小段 | 片段超过 3 秒被裁剪 | 正常行为；需要更长用 `--duration` |
| 微信里不能按实况发送 | 微信 iOS 8.0.61+ 才支持实况照片，且灰度开放、默认关闭 | 在微信大图预览里手动打开「实况」开关；微信对第三方生成、格式不规范的实况照片可能不支持 |

## 微信的额外限制

微信对实况照片的支持有版本与灰度门槛，并且腾讯客服说明「第三方软件生成的格式不规范的实况照片不支持作为实况发送」。如果 iPhone 相册里已经是实况照片但微信仍不行，优先确认：微信版本是否 ≥ 8.0.61、是否被灰度到、发送时是否选中「实况」而非「原图」。
