# 本地媒体处理

可独立用于剪辑、转码、图片、音频、字幕和可迁移导出，不需要视频项目、Agent 循环或生成账号。身份与接口以 [manifest.json](manifest.json) 为准，不自动进入默认组合。

宿主安装 FFmpeg/ffprobe，创建 `FFmpegProcessor(工作区)`，显式挂载 `processing_plugin(processor)` 提供 `media.processing.v1`；按需挂载 `transforms_plugin(processor)` 提供 `media.transforms.v1`。图片处理、联系表、透明图层和烧录字幕额外需要 [Pillow](../../../../pyproject.toml)，仅安装到使用该能力的宿主环境。烧录字体必须明确指定工作区文件，不自动替换平台字体、不下载模型、不管理凭据。

`MediaProcessingPlugin` 提供探测、渲染、缩略图、音频提取、纯时间线编辑、字幕转换和 FCPXML 工具。[MediaTransformsPlugin](../media_transforms/README.zh-CN.md) 单独提供图片、预览、联系表、字幕文件和归档工具。显式注册行为类、启用清单 ID，并授予必要的 `media_processing_read` / `media_processing_write`。YAML 仅接受 enabled；资源对象由宿主注入。

## 编辑契约

`RenderSpec.clips` 和 `RenderSpec.timeline` 必须二选一。输出 H.264/AAC MP4。顺序片段支持时间裁切、偶数像素画面裁剪、缩放补边、静图、0.25–4 倍速、原声音量/静音与音频淡入淡出。多轨时间线支持视频、透明图片、独立音轨、文字和字幕；明确保存层级、位置、透明度、空隙、轨道显隐/静音/锁定、时间偏移及淡入淡出。

`TimelineEdit` 纯函数执行添加、修改、删除、拆分及轨道修改，不自动保存项目。波纹增删只移动同轨后继片段；明确声明的文档总时长保留尾部空白。需要历史时把结果保存为新项目版本。累计切点对齐输出帧，零帧片段报错；临时 PCM 音频补足已耗尽音轨，最后统一编码。规范化片段核对实际视频帧数及音轨时长，音乐单独循环混音。探测尺寸和裁剪坐标考虑视频旋转元数据。视频导出会重新编码，不是无损流复制。

`Caption`、`CaptionStyle` 及字幕纯函数支持 SRT/VTT 和严格 JSON：`{"segments": [{"start": 0, "end": 1, "text": "..."}]}`。字幕必须非空且在成片范围内；软字幕保留文本/时序，样式字幕要求 burn 模式。栅格字幕支持明确字体、颜色、背景、上/中/下位置、自动换行、关键词高亮及淡入，无需 FFmpeg drawtext/libass。排版放不下直接报错。`CaptionFileRequest` 支持平移、变速和重新分段，不覆盖源文件。ASR 原始输出由供应商适配器转换到该结构，不静默丢弃未知元数据。

`ImageRequest` 支持裁剪、缩放、顺时针旋转、镜像、矩形/椭圆标注、模糊、蒙版及宫格拆分；标注坐标针对变换后的图片。宫格输出按编号命名，保留原图。`ContactSheetRequest` 按明确时间点生成带时间标签的联系表；preview 创建限制宽度的 H.264 预览，不替换原片。

## 导出与资源

`export_fcpxml(processing, spec, title)` 返回 FCPXML 1.10，包含素材引用、时序、空隙、轨道、基础标题及音量曲线。`ExportBundleRequest` / `export_bundle` 输出 ZIP，包含原素材及字体、完整 `timeline.json`、FCPXML、可选 SRT、SHA-256 清单和 `interchange.txt`。使用相对路径，可解压到新工作区，从 JSON 读取 RenderSpec 后选择未占用输出路径再渲染。ZIP 不压缩以降低 CPU；复制时核对源哈希。

FCPXML 是交换子集：画面裁剪、详细排版和视觉淡入淡出仍保存在规范 JSON 中，XML 注释和归档说明明确列出差异。Final Cut/Resolve 原生导入及排版一致性仍需应用侧验收；通过 [Apple DTD](https://developer.apple.com/documentation/professional-video-applications/document-type-definition) 校验不等于原生应用验收。

所有路径限制在工作区，禁止覆盖已有输出，临时文件清理后原子发布成品。每个处理器串行执行，一次一个 FFmpeg 子进程，编解码/滤镜单线程。图片、字幕与归档计算在独立 spawn 进程中执行，沿用处理器超时。取消先终止并回收工作进程，再清理临时文件；关闭先终止活跃工作进程，再等待操作锁。本地急停验收总时限为 5 秒。Python 脚本入口须使用 `if __name__ == "__main__"` 保护。先关闭 host，再 `await processor.close()`；工厂不接管注入资源。字体、文本、JSON、深度/网格和归档等明确的非流格式只返回文件哈希，不伪造音视频流。配置、编码器、输入、尺寸、资源或命令错误直接传播。

[host.py](host.py) 明确列出宿主导出；跨插件 DTO/协议见 [contracts.py](contracts.py)。参考[公开装配](../../../../tests/video_workstation/suite.py)、[多轨验收](../../../../tests/video_workstation/test_multitrack.py)及[导出回归](../../../../tests/video_workstation/test_export_and_regressions.py)。串行运行测试，安装 FFmpeg、Pillow，并用 `AXC_MEDIA_TEST_FONT` 指定已有 TrueType 字体（macOS 测试默认 Arial）。这些验证不代表真实 AI 生成质量。

Python 可选依赖通过 `pip install "axc-agent-engine[media]"` 安装；FFmpeg 和明确字体仍由宿主提供。

[本地媒体示例](../../../../examples/16_media/README.md)
