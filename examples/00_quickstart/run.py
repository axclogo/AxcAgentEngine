import asyncio  # 启动异步程序
from pathlib import Path  # 读取本目录的契约数据

from axc_agent_engine.host import (  # 宿主和模型  # 插件装配  # 内存资源  # 契约数据
	AgentModels,
	InMemoryTaskArtifactStore,
	InMemoryTaskStore,
	LLMConfig,
	OpenAIClient,
	PluginRegistry,
	ReActPlugin,
	RequirementRevision,
	TaskContract,
	TaskResources,
	VerificationRecord,
	VerifierRegistry,
	create_host,
	result_hash,
	task_runtime_plugin,
)


async def verify(request):  # 定义独立验收规则，模型不能自行决定通过
	result = request.record.attempts[-1].result  # 读取本次候选结果
	return VerificationRecord(
		check_id=request.check.check_id,
		verifier_id="five",  # 绑定检查规则
		contract_hash=request.record.contract.digest,
		result_hash=result_hash(result),
		passed=result.output == 5,
	)  # 验证数值


async def main(model):  # 接收本程序创建并负责关闭的模型客户端
	registry = PluginRegistry()  # 创建行为插件注册表
	registry.register_plugin(ReActPlugin)  # 允许模板使用 ReAct 策略
	verifiers = VerifierRegistry()  # 创建独立验收器注册表
	verifiers.register_verifier(
		"five", verify, description="Require integer 5", rule_schema={"type": "object"}
	)  # 注册规则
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
