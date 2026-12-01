# 快速上手

[文档导航](README.md) · [SDK 详细接入](SDK.md) · [插件开发](PLUGIN_DEVELOPMENT.md)

先运行不需要模型账号的示例，理解事件和任务结果，再接入自己的模型。以下安装命令在本仓库根目录执行，使用当前源码，不依赖包索引上的版本是否已同步。

## 安装

需要 Python 3.11 或更新版本。创建并激活虚拟环境后安装：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install .
```

Windows PowerShell 使用 `.venv\Scripts\Activate.ps1` 激活环境。

HTTP API、MCP 和 Burr 是可选集成，按实际需要安装：

```bash
python -m pip install ".[api]"
python -m pip install ".[mcp]"
python -m pip install ".[workflow]"
```

默认工作流使用内存实现；安装 Burr 不会自动切换运行方式。[可选工作流插件说明](../axc_agent_engine/plugins/workflow_runtime/README.zh-CN.md)包含显式装配方式。

## 不接模型，先体验运行过程

```bash
python examples/09_live_input/run.py
python examples/09_live_input/run.py --cancel
python examples/09_live_input/run.py --fork
python examples/10_task_runtime/run.py
```

| 命令 | 应观察到什么 |
| --- | --- |
| 示例 09 | 原计划收到插话后调整，最终 `done` 回执包含已处理的消息 ID |
| 示例 09 `--cancel` | 收到 `cancelled` 终态 |
| 示例 09 `--fork` | 父运行完成，子分支使用新要求独立完成 |
| 示例 10 | 任务结果经过独立验收，状态为 `accepted` |

示例 09 的模型是本地模拟实现。它验证执行流程，不衡量真实模型能力。示例 10 展示任务契约；普通运行的 `done` 与任务的 `accepted` 是不同概念。

## 接入自己的模型

下面创建一个最小 ReAct Agent。界面、模型账号和外部资源都由宿主应用管理。

在工作目录创建 `agent.yaml`：

```yaml
name: assistant
description: Answer questions through the configured model.
system_prompt: Give clear and concise answers.
runtime:
  max_rounds: 8
plugins:
  react:
    enabled: true
```

创建 `main.py`：

```python
import asyncio
import os

from axc_agent_engine.adapters.llm.client import OpenAIClient
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.plugins.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.react.plugin import ReActPlugin


async def main():
    registry = PluginRegistry()
    registry.register(ReActPlugin)
    model = OpenAIClient(LLMConfig(
        base_url=os.environ["AXC_LLM_BASE_URL"],
        api_key=os.environ["AXC_LLM_API_KEY"],
        model=os.environ["AXC_LLM_MODEL"],
    ))
    engine = create_agent_host(plugin_registry=registry)
    try:
        template = engine.load_agent_template("agent.yaml")
        agent = template.instantiate(models=AgentModels(default=model))
        print(await agent.chat("解释一下你能帮我做什么。"))
    finally:
        await engine.close()
        await model.close()


asyncio.run(main())
```

设置 `AXC_LLM_BASE_URL`、`AXC_LLM_API_KEY` 和 `AXC_LLM_MODEL` 为你的供应方配置，再执行 `python main.py`。`base_url` 使用供应方的 Chat Completions API 基地址。不要把密钥写进 YAML 或提交进仓库。

宿主注册行为插件，YAML 负责启用与配置。只启用一个执行策略时自动选择它；启用多个策略时必须在 `runtime.strategy` 点名。`create_agent_host()` 明确装配官方基础运行时，根包的 `Kernel()` 则是没有业务能力的通用基座。

`engine.close()` 释放引擎拥有的运行资源；外部注入的模型、存储和客户端由宿主关闭。异常清理、重试和自定义组合见[插件生命周期](PLUGIN_DEVELOPMENT.md)。

## 加入工具或任务能力

- 工具：在宿主注册 `BuiltinToolsPlugin` 或自定义行为插件，并配置相应能力权限。命令工具必须显式注入执行器，见[内置工具说明](../axc_agent_engine/plugins/builtin_tools/README.zh-CN.md)。
- 规划：注册 `PORPlugin`，选择 `plugins.por.mode`；参考[示例目录](../examples/README.md)和 [POR 插件](../axc_agent_engine/plugins/por/README.zh-CN.md)。
- 持久任务：宿主创建任务存储、产物存储和验收器，再挂载 `task_runtime_plugin(resources)`；完整装配见[任务运行时](TASK_RUNTIME.md)。仅启用 collaboration/swarm 的 YAML 不会自动创建这些资源。
- HTTP 接入：参见 [API 文档](API.md)。实现的是明确的 Chat Completions 子集，请按能力接口确认支持范围。

配置参数、运行中插话、输出视图和 CLI 命令继续查阅 [SDK 指南](SDK.md)。
