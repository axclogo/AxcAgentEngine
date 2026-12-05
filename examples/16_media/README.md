# 本地媒体加工与交付

不需要 Agent 或生成账号。通过公开宿主服务读取工作区视频，剪出指定时长、生成 320×180 MP4 和 PNG 预览，执行尺寸/流/时长审查，保存带原素材的可迁移 ZIP 及 `result.json`。原文件保留。

安装 `pip install 'axc-agent-engine[media]'`，宿主安装 FFmpeg/ffprobe。准备一个已有工作区及其中的有效视频（时长不小于指定时长）：

```bash
python -m examples.16_media.run --workspace /absolute/media-workspace --source input.mp4 --duration 2
```

`film.mp4`、`preview.png`、`editable.zip`、`result.json` 必须是新输出；重复运行选择新工作区，不覆盖已有产物。Python 调用入口为 `await main(workspace, source, duration)`。脚本入口使用 `__main__` 保护，图片/归档工作进程可被取消并回收。关闭宿主后再关闭宿主持有的处理器。

协议、格式和失败边界见[媒体处理](../../axc_agent_engine/plugins/media/media_processing/README.zh-CN.md)与[媒体审查](../../axc_agent_engine/plugins/media/media_review/README.zh-CN.md)。本例只证明技术规则，不包含真实 AI 生成、语义审片或原生剪辑软件导入。回归见 `tests/video_workstation/test_examples.py`。
