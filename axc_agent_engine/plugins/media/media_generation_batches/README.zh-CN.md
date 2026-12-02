# GenerationBatchesPlugin

为 生成报价及宿主已授权批次的读取、有限推进和取消 提供可选 Agent 工具。[host.py](host.py) 显式导出 `GenerationBatchesPlugin`；身份与依赖以 [manifest.json](manifest.json) 为准。消费 `media.generation.batches.v1`，不提供资源实例，不管理凭据。

从[服务插件](../media_generation/README.zh-CN.md) 挂载 `generation_batches_plugin(service)`，显式注册本行为类，在 YAML 启用清单 ID，并按需授予 `media_generation_read / media_generation_write`。YAML 只接受 enabled。读取和报价不构成费用授权；服务缺失在激活时失败，操作错误直接传播。关闭释放服务借用，不关闭宿主数据库、处理器或供应商。

参数、资源归属及失败契约统一见[服务文档](../media_generation/README.zh-CN.md)，不重复维护。参考[公开宿主装配及执行测试](../../../../tests/video_workstation/test_batches_creative.py)。独立行为目录符合现有 behavior 注册约定，不需要修改内核或注册器。
