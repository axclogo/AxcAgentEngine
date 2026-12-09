# 快速开始

[工作方式](HOW_IT_WORKS.md) · [完整方法契约](SDK.md) · [升级指南](MIGRATION.md)

需要 Python 3.11+。正式发行版使用 `python -m pip install "axc-agent-engine==4.0.2"`。开发本项目则在仓库根目录执行 `python -m pip install -e ".[dev,api]"`。
只运行 SDK 时不需要 api extra。模型凭据属于宿主，不放进 Agent YAML。

## 30 行：创建、加载、对话、提交任务

下面代码与 [examples/00_quickstart/run.py](../examples/00_quickstart/run.py) 逻辑相同；此处压成 30 行并逐行中文说明，脚本遵守项目标准格式。
所有引擎导入只来自 `axc_agent_engine.host`。代码之外有三个明确的数据文件，不包含隐藏初始化逻辑：

- [agent.yaml](../examples/00_quickstart/agent.yaml)：启用 ReAct。
- [requirement.json](../examples/00_quickstart/requirement.json)：需求首版，要求 2+3 等于整数 5。
- [task.json](../examples/00_quickstart/task.json)：任务、输出格式和引用验收器。

最后一行的端点、密钥和模型名需要改成你实际可用的 OpenAI Chat Completions 服务配置。
本地受控 HTTP 服务用于自动验证此示例，不是库偷偷提供的默认模型。

```python
import asyncio  # 启动异步程序
from pathlib import Path  # 读取本目录的契约数据
from axc_agent_engine.host import create_host, AgentModels, LLMConfig, OpenAIClient  # 宿主和模型
from axc_agent_engine.host import PluginRegistry, ReActPlugin, TaskResources, task_runtime_plugin  # 插件装配
from axc_agent_engine.host import InMemoryTaskStore, InMemoryTaskArtifactStore, VerifierRegistry  # 内存资源
from axc_agent_engine.host import TaskContract, RequirementRevision, VerificationRecord, result_hash  # 契约数据
async def verify(request):  # 定义独立验收规则，模型不能自行决定通过
	result = request.record.attempts[-1].result  # 读取本次候选结果
	return VerificationRecord(check_id=request.check.check_id, verifier_id="five",  # 绑定检查规则
		contract_hash=request.record.contract.digest, result_hash=result_hash(result), passed=result.output == 5)  # 验证数值
async def main(model):  # 接收本程序创建并负责关闭的模型客户端
	registry = PluginRegistry()  # 创建行为插件注册表
	registry.register_plugin(ReActPlugin)  # 允许模板使用 ReAct 策略
	verifiers = VerifierRegistry()  # 创建独立验收器注册表
	verifiers.register_verifier("five", verify, description="Require integer 5", rule_schema={"type": "object"})  # 注册规则
	resources = TaskResources("demo", InMemoryTaskStore(), InMemoryTaskArtifactStore(), verifiers)  # 配置任务资源
	host = create_host(plugin_registry=registry, runtime_plugins=(task_runtime_plugin(resources),))  # 创建宿主
	try:  # 无论运行成功还是失败都释放资源
		template = host.load_agent_template("agent.yaml")  # 读取并校验模板，尚未调用模型
		agent = await template.instantiate(models=AgentModels(default=model))  # 绑定模型并加载 Agent
		print(await agent.run("你好"))  # 执行对话并打印最终文本
		revision = RequirementRevision.model_validate_json(Path("requirement.json").read_text())  # 读取首版需求
		await host.tasks.requirements.create(revision)  # 保存需求版本
		contract = TaskContract.model_validate_json(Path("task.json").read_text())  # 读取任务及验收要求
		print((await host.tasks.submit_task(contract, "sum-1")).status.value)  # 提交并显示 ready，尚未执行
	finally:  # 释放本程序持有的资源
		await host.close()  # 关闭宿主拥有的运行和插件
		await model.close()  # 关闭宿主外部创建的模型连接
if __name__ == "__main__":  # 直接运行本文件时启动
	asyncio.run(main(OpenAIClient(LLMConfig("http://127.0.0.1:8001/v1", "demo-key", "demo"))))  # 换成你的模型配置
```

从仓库根执行 `cd examples/00_quickstart && python run.py`。成功时先输出模型回答，再输出 `ready`。
`ready` 表示契约已经提交，不表示完成。模型请求失败、文件缺失、配置非法、插件缺失会直接抛出对应异常，
不会跳过对话后继续声称成功。实例的返回值可以直接用于下一步，不需要反复判空。

独立验收函数只有在执行任务时才被调用；它比较实际候选结果与整数 5，不相信模型自报成功。
本例只新增“宿主入口的完整最短路径”。继续看 [任务示例](../examples/10_task_runtime/run.py)，学习执行和验收。

## 不接外部模型也能验证

运行 `python -m pytest tests/docs -q --no-cov` 会用受控模型实际执行快速开始及各示例，核对回答、工具结果、
任务终态和文件。测试不会请求真实模型服务，不衡量真实模型推理质量。

循序示例从 [示例目录](../examples/README.md) 开始。每例说明只新增的概念；写插件的人再读
[插件开发](PLUGIN_DEVELOPMENT.md)，普通宿主无需先理解 Kernel、extensions 或 adapters 的内部组织。
