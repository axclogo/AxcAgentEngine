# 复用已选模型的创作草稿

[host.py](host.py) 公开 `VideoCreativePlugin`，复用宿主已选 `AgentModels.default` 和现有 `runtime.auxiliary_model` 服务，经过已有执行检查、用量记账及 hooks。不新增供应商选择器、客户端、密钥库或模型降级。清单 ID `video_creative` 只有可选行为入口，YAML 接受 enabled，工具需要 `video_creative_generate`。

将该类与选定推理插件一起显式注册、在 Agent YAML 启用，仍通过现有 AgentModels 注入模型。`video_creative_draft` 支持提示词优化、结构化分镜草稿、描述性素材提取及时间字幕翻译。输入保留原内容、指令、约束和风格；输出严格解析 JSON。分镜验证项目引用，翻译保持字幕数量与时间。结果返回原输入和草稿，不覆盖项目、不批准生成、不报告验收通过；选定结果另交项目插件保存。

模型始终归宿主。缺失服务/模型、非法 JSON、结构不符和模型错误直接传播；草稿质量仍需独立审查。[公开宿主测试](../../../../tests/video_workstation/test_batches_creative.py) 使用确定性回复核对调用路由，不证明真实模型质量。草稿复用公开项目数据结构，无需挂载项目存储。

注册元数据和接口依赖由 [manifest.json](manifest.json) 定义。
