# 插件开发指南

本文说明如何开发、注册、测试和分发插件。项目编码与架构规则以 [AGENTS.md](../AGENTS.md) 为准；文档入口见 [文档索引](README.md)。运行 Agent、配置模型和使用 CLI 见 [SDK 指南](SDK.md)。

## 1. 先确定插件提供什么

| 需求 | 实现方式 | 装配位置 |
| --- | --- | --- |
| 提供模型调用、存储、工具执行等可替换服务 | 通用 `Plugin`，由 `setup(scope)` 发布服务 | `Kernel.mount_sync()` 或 `await Kernel.mount()` |
| 为 Agent 增加工具、上下文处理或运行钩子 | 继承 `BasePlugin` | 宿主注册类，Agent YAML 启用 |
| 定义一次 Agent 运行的循环 | 继承 `ExecutionStrategyPlugin` | 同行为插件，使用 `runtime.strategy` 选择 |

`runtime`、`behavior` 是清单中的入口名称。一个插件可以只提供其中一种，也可以在同一目录提供多个入口；例如 ReAct 的运行时服务和行为策略共用一个插件包。 这里的入口名称不是目录分类：位于 `general/reasoning/react` 的 ReAct 和 `general/governance/risk_guard` 的风险插件也有运行时入口，不能根据是否位于 `runtime/` 推断入口类型。

`kernel/` 只管理注册、依赖、服务、事件和生命周期，不包含 Agent、任务、模型或工具业务。官方能力实现放在各自插件目录，公共扩展契约放在 `extensions/`，默认组合放在 `bundles/`。插件通过公开服务契约协作，不读取另一个插件的私有实现，也不在内部选择默认 bundle。

只在实际需要的地方添加接口、资源和清理逻辑。没有资源的插件不必编写空清理框架；没有插件依赖的清单填写空数组；不要为了假设性的动态篡改重复校验已解析的清单，或另建一套注册、依赖排序和关闭机制。

## 2. 目录与说明文件

仓库内实际插件使用 `axc_agent_engine/plugins/<分类路径>/<插件目录>/`，分类路径可为任意层级。外部插件在自己的 Python 包内采用相同结构，不需要修改引擎源码。下面的两个示例使用外部包 `demo_plugins`：

```text
demo_plugins/
├── __init__.py
├── label/
│   ├── __init__.py
│   ├── manifest.json
│   ├── plugin.py
│   ├── contracts.py
│   ├── README.md
│   └── README.zh-CN.md
└── echo/
    ├── __init__.py
    ├── manifest.json
    ├── plugin.py
    ├── README.md
    └── README.zh-CN.md
```

必须有 `__init__.py`、`manifest.json`、`plugin.py`、英文 `README.md` 和中文 `README.zh-CN.md`。`__init__.py` 可以为空；`contracts.py`、配置 schema、工具实现等文件按实际职责添加，不要求每个插件都拆出一套相同文件。

上述必需文件只适用于拥有清单的实际插件目录，分类目录只保留必要的 Python 命名空间，不放空 `manifest.json` 或 `plugin.py`。当前官方插件位于 `runtime/`、`general/`、`media/`、`video/` 和 `game/` 的各职责分类，具体清单见[插件目录](PLUGINS.md)；目录层级不表示父子插件、加载顺序或依赖关系。

插件身份来自 `manifest.package_id` 与入口 `manifest.id`，不得从目录名称推导。移动至其他分类时，YAML 仍写原入口 ID（如 `plugins.por.mode`），清单依赖和服务 ID 也保持不变。开发扫描递归寻找 `manifest.json`，以最近清单目录归属源码和 README；不要写死 `plugins/*/manifest.json` 或假设固定深度。该扫描用于开发检查、文档和打包，不能在运行时自动 import 或注册发现的所有目录。宿主显式 `register_plugin` / `register_plugins`，运行时服务显式 mount 或由 bundle 选择。

两份 README 应分别说明：插件用途、公开入口、清单依赖、最小配置、宿主需要提供的资源、资源由谁关闭，以及如何运行测试。维护同一份事实，不能让中英文说明给出不同接口。模型密钥、数据库连接和业务资源由宿主配置，不能写进清单。

## 3. Manifest 是唯一的注册元数据来源

清单只描述数据，不执行代码、不安装包、不创建模型或存储，也不通过字符串自动导入实现。宿主明确 import 需要的代码，再用统一入口解析清单：

```python
from pathlib import Path

from axc_agent_engine.kernel import load_manifest, parse_manifest

manifest = load_manifest(Path("demo_plugins/label/manifest.json"), entrypoint="runtime")
parsed = parse_manifest(Path("demo_plugins/label/manifest.json").read_text(), entrypoint="runtime")
assert parsed == manifest
```

`parse_manifest()` 接受 JSON 字符串或映射；`load_manifest()` 读取指定 JSON 文件。二者返回不可变的 `PluginManifest`，注册表与 Kernel 共用这套解析和接口绑定规则。

### 必填字段

| 位置 | 字段 | 含义 |
| --- | --- | --- |
| 包级 | `schema_version` | 清单格式版本，当前必须是整数 `1` |
| 包级 | `id` | 插件包 ID，解析后为 `manifest.package_id` |
| 包级 | `name`、`name_en`、`description`、`description_en` | 非空中英文显示名与职责说明；不在 config_schema 重复 |
| 包级 | `version` | 三段非负整数，例如 `1.0.0`；不接受前导零或预发布后缀 |
| 包级 | `entrypoints` | 非空对象，按入口名称保存各自的声明 |
| 每个入口 | `id` | 本入口的注册 ID，解析后为 `manifest.id` |
| 每个入口 | `dependencies` | 同一 Kernel 中必须存在的其他入口 ID |
| 每个入口 | `provides` | 本入口发布的服务接口 ID |
| 每个入口 | `requires` | 本入口使用的服务接口 ID |

所有字段均须存在，无依赖或接口时也要填写 `[]`。ID 使用字母或数字开头，后续可含字母、数字、`_`、`.`、`:`、`-`。入口名称也遵守此规则；同一包内入口 ID 不可重复。

解析拒绝未知字段、重复 JSON 键、错误类型、重复 ID、自依赖，以及同一接口同时出现在 `provides` 和 `requires`。缺少实际依赖、循环依赖和重复服务提供者在装配时拒绝，不能只靠清单解析判断整个组合可用。

行为类声明 `manifest`、`services` 和 `category`。`name`、`display_name`、`display_name_en`、`description`、`description_en`、`version`、`depends_on` 是由清单派生的只读视图，不再单独赋值，也不声明 `required_services`。`config_schema` 只声明配置字段，插件身份由注册表键和 manifest 决定。

## 4. 最小运行时插件：发布一个服务

创建 `demo_plugins/label/manifest.json`：

```json
{
  "schema_version": 1,
  "id": "label",
  "name": "示例标签",
  "name_en": "Example label",
  "description": "为示例插件发布由宿主选择的标签。",
  "description_en": "Publishes a host-selected label for example plugins.",
  "version": "1.0.0",
  "entrypoints": {
    "runtime": {
      "id": "label.runtime",
      "dependencies": [],
      "provides": ["example.label"],
      "requires": []
    }
  }
}
```

`demo_plugins/label/contracts.py` 是此插件的公开服务契约：

```python
from axc_agent_engine.kernel import ServiceKey

LABEL = ServiceKey[str]("example.label", str)
```

`demo_plugins/label/plugin.py`：

```python
from pathlib import Path

from axc_agent_engine.kernel import Plugin, Scope, load_manifest

from .contracts import LABEL


def plugin(label: str) -> Plugin:
	def setup(scope: Scope) -> None:
		scope.provide(LABEL, label)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime")
	return Plugin(manifest, setup, services=(LABEL,))
```

`services` 是清单中 `provides ∪ requires` 的精确类型绑定：不缺失、不重复，也不添加清单外的接口。方向由 JSON 决定，Python 代码不再保存第二份 `provides` / `requires`。

以下 `run_label.py` 可直接运行，不需要模型或 Agent：

```python
import asyncio

from axc_agent_engine.kernel import Kernel
from demo_plugins.label.contracts import LABEL
from demo_plugins.label.plugin import plugin


async def main() -> None:
	kernel = Kernel()
	try:
		kernel.mount_sync([plugin("ready: ")])
		assert kernel.require(LABEL) == "ready: "
		print(kernel.require(LABEL))
	finally:
		await kernel.close()


if __name__ == "__main__":
	asyncio.run(main())
```

同步 `setup` 使用 `mount_sync()`；需要 `await` 获取资源时，用异步 `setup` 配合 `await kernel.mount(...)`。`setup` 必须返回 `None`，并发布清单中声明的全部接口。

## 5. 最小行为插件：使用服务并提供工具

本例只要求 `example.label` 接口，不指定具体提供者。创建 `demo_plugins/echo/manifest.json`：

```json
{
  "schema_version": 1,
  "id": "echo",
  "name": "回声工具",
  "name_en": "Echo tool",
  "description": "返回带有宿主组合所提供标签的文本。",
  "description_en": "Returns text with the label supplied by the host composition.",
  "version": "1.0.0",
  "entrypoints": {
    "behavior": {
      "id": "echo",
      "dependencies": [],
      "provides": [],
      "requires": ["example.label"]
    }
  }
}
```

`demo_plugins/echo/plugin.py`：

```python
from pathlib import Path

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest
from demo_plugins.label.contracts import LABEL


class EchoPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (LABEL,)
	category = "capability"
	config_schema = config_schema(
		[PluginConfigField(key="suffix", label="后缀", label_en="Suffix", type="string", default="")],
	)
	tool_declarations = (
		ToolDeclaration(
			"echo", "回声", "Echo", "echo_read", "safe",
			description="Return the supplied text with a label.",
			parameters={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
			invocation="agent", availability=None,
		),
	)
	capability_declarations = (CapabilityDeclaration("echo_read", "safe"),)

	def initialize(self, config: dict, ctx: PluginContext) -> None:
		super().initialize(config, ctx)
		if ctx.capabilities is None:
			raise ValueError("EchoPlugin requires a service scope")
		self._label = ctx.capabilities.require(LABEL)
		self._suffix = config.get("suffix", "")

	def get_tools(self) -> list[ToolDefinition]:
		return [ToolDefinition.from_declaration(
			self.tool_declarations[0],
			ToolExecution(is_read_only=True, execute=self._echo),
		)]

	async def _echo(self, args: dict, context: dict) -> ToolOutput:
		return ToolOutput.text(f"{self._label}{args['text']}{self._suffix}")
```

这里 import 的是 `label.contracts` 公开契约，没有访问提供者实现。另一个运行时插件只要发布相同的 `LABEL` 契约，就可以替换 `label.runtime`。

### 宿主注册和 YAML 启用

创建 `agent.yaml`：

```yaml
name: echo_agent
runtime:
  allowed_capabilities: [echo_read]
plugins:
  react:
    enabled: true
  echo:
    enabled: true
    suffix: "!"
```

以下宿主函数接收已经配置好的模型 `llm`。模型的创建、凭据和关闭由调用方负责；插件不会替宿主创建它们。

```python
from axc_agent_engine.host import create_host, RunOptions
from axc_agent_engine.host import RuntimeInitializationError
from axc_agent_engine.host import LLMProvider
from axc_agent_engine.host import AgentModels
from axc_agent_engine.host import PluginRegistry
from axc_agent_engine.host import ReActPlugin
from demo_plugins.echo.plugin import EchoPlugin
from demo_plugins.label.plugin import plugin as label_plugin


async def run_echo(llm: LLMProvider) -> str:
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, EchoPlugin])
	try:
		host = create_host(plugin_registry=registry, runtime_plugins=(label_plugin("ready: "),))
	except RuntimeInitializationError as error:
		await error.close()
		raise
	try:
		agent = await host.load_agent_template("agent.yaml").instantiate(models=AgentModels(default=llm))
		return await agent.run("Call echo with text hello.", options=RunOptions(stream=False))
	finally:
		await host.close()
```

`create_host()` 是选择官方运行时组合的显式入口，默认行为注册表为空。注册类不等于启用；YAML 必须填写 `enabled: true`，只能引用已经注册的行为入口 ID。YAML 不 import 代码。

每个 Agent 必须选择执行策略。`runtime.strategy` 启用已注册的对应入口；不指定时，仅启用一个策略才可自动选中。上例只启用 ReAct。完整模型配置和运行入口见 [SDK 指南](SDK.md)，外部插件工程见 [自定义插件示例](../examples/05_custom_plugin)。

## 6. 插件 ID 依赖与接口依赖

| 声明 | 何时使用 | 查找范围 |
| --- | --- | --- |
| `dependencies: [other_behavior]` | 必须与特定插件入口共同启用 | 同一 Kernel 中的入口 ID |
| `requires: [example.label]` | 只要求一项能力，允许替换实现 | 当前作用域及可见的父作用域 |
| `services = (LABEL,)` | 把接口 ID 绑定到 Python 类型契约 | 与当前入口清单精确对应 |

行为插件各有自己的服务作用域，由每个 Agent 的行为 Kernel 管理；宿主运行时插件位于上层组合。因此上例的 `echo` 应要求 `example.label`，不能把上层的 `label.runtime` 填进本层 `dependencies`。

`ServiceKey[T](id, expected_type=None)` 提供类型标注；传入 `expected_type` 时还执行运行时类型检查。接口 ID 和类型契约必须一致。当前没有接口版本协商；破坏性接口变更使用新的服务 ID。

`Scope` 只允许插件发布所声明的服务、请求所声明的依赖或自己的服务。未声明的访问直接失败。不要绕过作用域去构造另一个插件、读取全局服务字典或持有其内部对象。

静态发现不构造插件、不运行工厂、不访问宿主资源：

```python
from dataclasses import asdict

manifest = registry.get_plugin_manifest("echo")
declaration = registry.get_plugin_declaration("echo")
schema = registry.get_plugin_config_schema("echo")
prerequisites = registry.get_plugin_dependencies("echo")
payload = asdict(declaration)
```

`get_plugin_dependencies()` 返回当前入口的插件 ID 依赖闭包，不包含自身；它不枚举服务提供者。依赖按拓扑顺序排列，同阶段按 `priority` 排序，仍并列时按依赖发现顺序排列。`declaration.depends_on` 只包含直接插件依赖。

需要构造参数时，可显式注册工厂：`registry.register_factory("echo", factory, plugin_cls=EchoPlugin)`。普通函数工厂必须提供元数据类，工厂在 create/load 时才执行；返回实例必须符合声明的类和清单。正常使用中保持类级声明稳定，不要在运行时修改注册身份。

## 7. 生命周期与资源归属

### 初始化和关闭

行为插件构造函数只创建本地状态。加载器先校验配置、依赖和接口，再运行 `initialize(config, ctx)`。依赖先初始化；独立行为按 `phase`（`pre`、`core`、`post`）和 `priority` 排序。禁用插件不进入运行钩子。

运行时插件使用 `Scope` 登记资源；行为插件在 `initialize` 获取资源，并在异步 `close()` 释放自己拥有的资源。也可利用其 `ctx.capabilities` 登记作用域清理，但同一资源只保留一个释放责任方，不要同时在 `close()` 和 `defer()` 重复释放。

| 接口 | 用途 |
| --- | --- |
| `scope.defer(cleanup)` | 登记自有资源清理；支持同步或异步回调 |
| `scope.before_close(stop)` | 在消费者关闭前停止后台生产者或调度，不提前销毁消费者仍需使用的服务 |
| `scope.on(event, handler)` | 注册随作用域自动撤销的事件监听 |
| `scope.child()` / `kernel.child()` | 建立独立的资源或插件生命周期 |

资源取得后立即登记清理，确保后续初始化失败也能释放。`close()` 应能处理部分初始化；清理失败保留重试，不把失败当成成功。Kernel 先停止后台工作，再关闭消费者，最后按依赖逆序释放提供者；被活跃消费者借用的服务不能提前卸载。长期消费者用子作用域持有服务，宿主通过根作用域查询一次不等于长期借用。

行为插件的 `close()` 每次清理限时 5 秒；到期抛 `ExecutionTimeoutError` 并由 Kernel 保留重试，即使插件吞掉取消并返回，也不会记录为关闭成功。插件自己的 `TimeoutError` 或取消清理异常保持原对象，并随清理错误组传播。

初始化、工具绑定或策略绑定失败会回滚；正常关闭复用同一套 Kernel 生命周期。模板只有 `await template.instantiate(...)` 一个入口；失败返回前等待回滚。清理失败仍由宿主保留，可在资源恢复后重试 `close()`。

直接传入的行为实例只支持已有行为的生命周期接管，不会重新运行 `initialize`。需要发布服务的行为插件必须通过注册表初始化；已经归属某个 Scope 的行为集合不能转交另一个 Scope。普通应用优先使用上述注册表与模板入口。

### 宿主资源与插件服务

`PluginContext.resources` 存放宿主提供的业务资源；`PluginContext.capabilities` 是声明式插件服务作用域。前者不替代清单中的插件接口依赖，后者不负责创建宿主数据库或凭据。

宿主通过 `create_host(resources=..., services=HostServices(...))` 注入资源。插件借用模型、存储、客户端时，不擅自关闭它们；只有明确由插件创建并拥有的资源才由插件清理。资源为 `None` 表示缺失，不能因为对象的布尔值为假就替换它；流接收器、状态工厂和工作流工厂也遵守此规则。

`HostServices` 只接受宿主资源，不包含 `kernel` 或 `workflow_runtime_factory`。自定义基座在插件开发层通过 `bundles.default.runtime_scope(parent)` 创建隔离子基座，再取得 `AGENT_HOST_FACTORY`：

```python
from axc_agent_engine.bundles.default import runtime_scope
from axc_agent_engine.extensions.runtime_services import AGENT_HOST_FACTORY

with runtime_scope(parent) as child:
	host = child.require(AGENT_HOST_FACTORY)(kernel=child, services=services, plugin_registry=registry)
	child.mount_sync(extra_plugins)
# Successful composition transfers the child to Host. 成功装配后子基座交由 Host 拥有。
# Later: await host.close(); parent stays host-owned. 随后关闭 Host，父基座仍由调用者拥有。
```

`runtime_scope(parent)` 不补齐父基座缺失的服务；`runtime_scope(None)` 显式选择官方默认组合。该同步上下文只界定装配事务，成功退出不会关闭对象；调用方随后 `await host.close()`，或在未创建 Host 时 `await child.close()`。装配失败通过 `RuntimeInitializationError` 保留待清理子基座，调用 `await error.close()` 可重试；父服务不会被该清理销毁。原始 `Host` / `Agent` 仍要求已装配的 Kernel / Scope，不在内部选择默认实现。

工作流通过 `plugins.runtime.workflow_runtime.workflow_runtime_plugin(factory)` 发布 `WORKFLOW_FACTORY`。把该描述符加入选定的运行插件组合，替换默认工作流提供者后再挂载；不得同时注册两个同接口提供者。每个 Agent 从服务取得工厂并创建自己的工作流实例。完整示例见[工作流插件](../axc_agent_engine/plugins/runtime/workflow_runtime/README.zh-CN.md)。

### 失败边界

缺少资源、错误配置、依赖不满足和 hook 失败均直接报错。只捕获接口明确约定、可以处理的具体异常；不要把未知程序错误改为空结果、默认模型或普通工具拒绝。

`await kernel.mount(...)` 会等待失败批次的回滚。`mount_sync(...)` 不能等待异步清理，失败后调用方仍持有 Kernel，必须 `await kernel.close()`。不要在构造函数中启动或嵌套运行事件循环。

bundle 同步装配失败时，普通异常通过 `RuntimeInitializationError` 保留 `original` 和可清理的 `kernel`；如上例所示清理后继续传播。取消等进程控制异常保留原类型，其 `runtime_initialization` 属性携带清理句柄。完整关闭、事件通信与回滚语义见 [Kernel 文档](../axc_agent_engine/kernel/README.zh-CN.md)。

## 8. 行为插件必须遵守的契约

### 配置和静态声明

所有行为插件必须提供 `config_schema`。`PluginConfigField` 支持字符串、整数、数字、布尔值、对象和数组，可声明默认值、枚举、必填项、`children` / `item_schema`。加载器补充 `enabled`，在初始化前拒绝未知配置字段和错误类型。schema 的默认值用于说明和校验；实现读取可选字段时仍应明确采用声明的默认值。

类级 `category` 必填，取 `strategy`、`resource` 或 `capability`。`tool_declarations`、`capability_declarations` 必须覆盖全部固定工具，包括被配置开关隐藏的工具；无工具或能力时使用空元组。`required_resources` / `optional_resources` 必须覆盖插件实际读取的宿主资源，两者不能重叠。声明不能依赖构造函数、宿主资源或运行状态。

- 名称、英文名、用途说明和版本只从 manifest 读取；`config_schema` 只声明配置字段，不再接受插件级显示元数据。
- `ToolDeclaration.description` 是模型读取的英文协议说明，`display_name` / `display_name_en` 是给人看的显示名；`parameters` 是完整 JSON Schema。随配置变化的 Schema 通过 `tool_declarations_for(config)` 生成。
- `invocation="agent"` 必须指定 Agent；`invocation="standalone"` 才能由 `Host.call_tool` 执行。策略插件不声明工具。
- `availability` 使用 `ConfigAvailability` 或 `ResourceAvailability`，引用的配置键或资源必须真实存在；不能用自由文本代替。
- 所有非空工具 capability 必须有对应能力声明。工具风险和能力风险是不同信息，`safe` 不等于自动授权；高风险工具必须有可供宿主授权的非空 capability。
- 运行时定义用 `ToolDefinition.from_declaration()` 生成；`ToolDefinition` 只保存声明与执行策略，名称、显示名、说明、参数、能力和风险通过声明只读读取。`@tool` 也会生成并携带完整声明。注册时核对实际工具集合与声明；动态工具使用 `dynamic_tools=True` 且必须携带声明。批量注册通过 `register_many(tools, plugin_name=...)` 记录来源，`Agent.tools` 的 `ToolDescription.plugin_name` 返回该值。
- 宿主操作通过 `host_operations` 声明，不注册为模型工具。`exclusive_host_operations` 是它的无重复子集，要求会话空闲并受同一生命周期管理。

字段签名、内置工具清单、文件预览与宿主操作见 [插件声明](PLUGIN_DECLARATIONS.md)，授权边界见 [安全模型](SECURITY_MODEL.md)。

### 钩子和状态

只实现需要的钩子。同步的 `inject_context`、`pre_llm_call`、`should_stop` 必须保持轻量；异步钩子可等待 I/O，不能阻塞运行事件循环。

| 钩子 | 约定 |
| --- | --- |
| `on_execution_start` / `on_execution_end` | 异步，运行开始与终结通知 |
| `transform_messages(messages, ctx, current_message="")` | 必须是异步函数，返回消息列表 |
| `pre_llm_call` / `post_llm_call` | 前者同步变换消息与工具，后者异步观察响应与耗时 |
| `pre_tool_call` | 异步，返回 `(allowed, arguments)` 或 `PreToolCallDecision`；`allowed` 必须是布尔值 |
| `post_tool_call` / `on_tool_call_failed` | 异步，分别处理返回的 `ToolOutput` 和调用失败 |
| `on_round_end` / `should_stop` | 前者异步观察轮次，后者同步返回布尔停止标志和原因 |
| `on_execution_complete` | 异步返回最终文本 |

完整签名以 [BasePlugin](../axc_agent_engine/extensions/base.py) 为准。取消应沿异步调用传播；使用 `aclosing` 或 `finally` 释放自己持有的异步生成器。

插件实例属于一个 Agent，会被并发运行共用。当前请求、轮次计数和反思内容放在 `ctx.get_plugin_state(self.name)`；持久状态按 tenant/user/agent/session 分区，不保存在共享实例的“当前会话”字段里。会话 reset/rewind 的插件清理钩子与宿主接口见 [会话文档](SESSIONS.md)。

### 工具结果、参数和副作用

工具必须返回 `ToolOutput`，并准确声明 `is_read_only`、capability、风险和超时。注册时先用 JSON Schema 校验参数声明是否合法，错误的可选或嵌套声明也会立即失败。执行时的通用值校验只覆盖顶层必填项、布尔属性声明、类型、枚举、数字边界和字符串长度；递归值、格式、组合规则和额外字段限制由工具或无副作用的异步 `validate_arguments` 校验。声明合法不等于所有值规则都会自动执行；具体类型、期限与回执契约见 [工具运行插件](../axc_agent_engine/plugins/runtime/tool_runtime/README.zh-CN.md)。

参数与资源的无副作用校验应在写入发生前完成。写工具可以使用 `context["tool_call_id"]` 作为外部幂等键；取消不会撤回已经产生的副作用。普通检查点记录工具已返回，与契约任务确认副作用已结算是不同边界。任务内错误返回或结果未知的写入必须遵循 [任务核对协议](TASK_RUNTIME.md#取消与副作用)，不能通过普通错误返回或 `tracks_effects=False` 绕过。

`ToolOutput.llm_view` 应保留模型完成任务所需的完整结果：列表含完整标识，内容默认完整返回，局部读取由显式参数表达。不默认截断、不只返回计数，也不把 summary 当作唯一内容。过大结果完整写入 `ArtifactStore`，在视图中给出 artifact ID 和后续读取方式；`context_view()`、`display_view()`、`durable_summary()` 不接收截断参数。存储注入和 artifact 生命周期见 [SDK 指南](SDK.md)。

### 接入辅助模型及现有能力

辅助模型调用使用公开契约，不能 import 模型插件私有实现：

```python
from axc_agent_engine.extensions.model_calls import AUXILIARY_MODEL, auxiliary_text

# On the plugin class: services must include every manifest interface.
# 在插件类上：services 必须包含清单声明的全部接口。
services = (AUXILIARY_MODEL,)

# Inside an async hook bound to the Agent run. 在已绑定 Agent 运行的异步钩子中使用。
result = await auxiliary_text(plugin_ctx.utility_model, prompt, purpose="my_plugin.extract")
```

相应入口的 `requires` 必须包含 `runtime.auxiliary_model`。供应方使用 `chat` 返回含实际 usage 的 `LLMResponse`；不要通过丢失计量的 `ask` 捷径调用。辅助请求执行预算和取消检查，记录用量，并通过 `post_llm_call` 的 `response["kind"] == "auxiliary"` 区分；后置 hook 不应递归发起辅助调用。独立单元测试可用 `bind_model_services(scope)` 显式绑定服务。

对现有插件提供资源时，还须满足它们自己的数据协议：

- compress 的外部召回资源方法、返回格式和作用域要求见[插件说明](../axc_agent_engine/plugins/general/context/compress/README.zh-CN.md)。
- memory 的模型提取格式、存储作用域和恢复约束见[插件说明](../axc_agent_engine/plugins/general/context/memory/README.zh-CN.md)。
- 契约任务使用任务插件公开的 `TASKS` 服务。插件不自行构造任务数据库、产物存储或验收注册表；不从不可信模型工具直接调用可信宿主入口。模型提交、核对和人工交互分别见 [任务运行时](TASK_RUNTIME.md)与[交互通道](PLUGIN_DECLARATIONS.md#人工交互通道)。

## 9. 自定义执行策略

继承 `ExecutionStrategyPlugin`，提供行为清单、配置 schema 和 `create_loop(runtime)`。每个请求创建新的循环实例；`run(message, state)` 是异步生成器，必须产出 `DONE`、`ERROR` 或 `CANCELLED` 之一。执行器在首个终止事件关闭生成器，并负责运行钩子、最终用量和检查点。可运行实现见 [自定义循环示例](../examples/08_custom_loop)。

### StrategyRuntime

| 操作 | 责任 |
| --- | --- |
| `begin_round()`、`check_cancelled()` | 每轮递增预算计数，并在长操作之间检查取消 |
| `history()`、`append_message(message)` | 读取独立历史快照、追加消息 |
| `call_model(user_message, tools=None)` | 经过消息变换和模型钩子；转发 `Event`，处理最终 `ModelReply.message` |
| `tool_schemas()`、`await execute_tools(calls)` | 经权限与审计执行包含 `id`、`name`、`arguments` 的标准工具调用 |
| `append_tool_results(results)`、`await end_round(...)` | 保存结果并通知轮次钩子 |
| `await receive_messages()` | 在自定义决策边界接收待处理指令 |
| `await save_state(kind, state, forkable=False)` | 保存可序列化策略进度，消息、游标与用量仍由执行器管理 |

转发 `call_model()` 时使用 `async with aclosing(...)`。官方模型调用路径会在下一次请求前接收运行中插话；不经过此路径的循环应自行在决策边界调用 `receive_messages()`。恢复时默认输入从 `message` 和历史读取；需要在自身决策边界处理恢复输入的策略可设置 `defer_resume_input=True`。宿主投递、回执、恢复和跨进程路由见 [SDK 的运行中插话](SDK.md#运行与事件)。

### 状态版本与可分叉切点

`state_version` 是从 `1` 开始的正整数，与清单的插件发布版本不同。检查点必须有策略 ID 和状态版本；版本变化时，在创建循环、运行 hook 或工具前对独立副本调用 `migrate_state(state, from_version)`。默认实现拒绝其他版本，自定义迁移返回字典或 `None`，只转换自己的数据。

```python
# Methods on a strategy whose previous payload used "position".
# 策略内部示例：旧状态使用 position 字段。
state_version = 2


def migrate_state(self, state, from_version):
	if from_version == 1:
		return None if state is None else {"next_step": state["position"]}
	return super().migrate_state(state, from_version)
```

保存进度后，恢复必须从该状态继续，不能重做已记录完成的工作。仅当派发的工作都已结束、结果进入历史、状态指向下一步时，才保存 `forkable=True`；未结算写入仍会阻止分叉。

需要继承会话私有数据的行为插件实现同步 `capture_session(ctx)`，返回可序列化字典；异步 `restore_session(ctx, state)` 在子分支首次续跑前安装副本，须允许存储失败后的重复安装。写入 `plugin_scopes` 的插件还要实现 `fork_scope(scope, source, target, state)`，核对可信身份并返回非空作用域字符串或 `None`。恢复已有分支时来源与目标相同，应保留保存的作用域。无法按历史切点重建私有外部资源的插件声明 `supports_session_fork=False`。

无需继承状态的插件保留默认实现。会话分叉 API 和失败处理见 [会话文档](SESSIONS.md#fork-and-rewind)，持久执行边界见 [架构文档](ARCHITECTURE.md)。

## 10. 测试与分发

测试应覆盖本插件真实承担的契约，不为未支持的使用方式另建兼容路径。按插件能力选择以下检查：

1. 清单能由统一解析器读取，入口、typed bindings 和公开类一致；必需服务缺失时装配失败。
2. 默认配置、显式配置和无效配置；静态工具清单覆盖所有配置开关，实际工具说明、显示名、参数、调用方式、能力和风险与声明一致。
3. 工具成功与失败、参数拒绝、`ToolOutput.llm_view` 信息完整性；写工具的幂等或未知结果处理。
4. 有自有资源时验证部分初始化失败、正常关闭、清理失败重试和取消；宿主资源不被插件关闭。
5. 有运行状态时验证并发隔离、保存与恢复；策略额外验证终止事件、预算、取消、工具拒绝及状态迁移。
6. 跨插件依赖通过公开服务注入，替换提供者后消费者无需更改实现。

策略测试可复用 `axc_agent_engine.plugin_support.testing` 中的 `assert_isolated_runs`、`assert_stream_contract`、`assert_cancellable_run`、`assert_stream_closes`、`assert_tool_denied`。使用确定性模型，核对实际终态和副作用，不把“没有抛异常”当成执行成功。

仓库内相关测试入口：

```bash
python -m pytest -q tests/kernel tests/plugins/test_official_manifests.py tests/plugins/test_manifest_registry.py
python -m pytest -q tests/plugins/test_behavior_kernel.py tests/plugins/test_plugin_declarations.py
python -m pytest -q tests/engine/test_example_strategies.py tests/engine/test_strategy_state_versions.py
```

分发包必须包含插件代码、`manifest.json`、两份 README 和运行时读取的资源。根据实际构建工具配置 package data；不要只在源码目录验证 `Path(__file__).with_name("manifest.json")` 可读。

使用 `python -m build` 构建 sdist 和 wheel，再在干净环境安装 wheel，从源码目录外运行导入、清单解析和至少一个真实装配测试。涉及可选第三方依赖时，在宿主安装对应 extra 或插件自己的依赖；清单不会安装 Python 依赖，也不会自动启用插件。模型、API、任务和会话的完整宿主接入分别见 [SDK](SDK.md)、[API](API.md)、[任务运行时](TASK_RUNTIME.md)、[会话](SESSIONS.md)。


## 插件宿主接口与静态可加载清单

插件需要宿主实现资源或在 Agent 运行外操作能力时，唯一稳定入口是 `plugins/<分类路径>/<插件目录>/host.py`，用显式 `__all__` 列出必要协议、DTO 与服务。README/README.zh-CN 必须写明宿主职责、导入路径、返回值、异常和副作用；不可要求宿主从 `support/`、`service.py` 或提示词模块导入。实现可在私有模块中重构，不加兼容导入路径。主 `axc_agent_engine.host` 已公开的注册类及共享资源不在插件 host 重复导出。

宿主入口不等于插件间服务接口。某类型出现在 `host.py.__all__`，不意味着另一个插件可以直接构造或调用该实现。插件间交互须使用明确发布的 `contracts.py` / `ports.py` 协议及服务 key，按 manifest 声明依赖并通过作用域取得实现；目录相邻、同一分类或共享宿主出口均不产生依赖授权。

`ToolDeclaration.loadable` 明确是否允许按名字写入插件 load/defer，默认 False；`availability` 使用结构化配置或资源条件，`None` 表示始终可用。builtin_tools 的普通 17 项为 True，tool_search 为 False 且 availability 为 defer 非空。固定自动工具无需 loadable=True；MCP 动态发现仍由 `PluginDeclaration.dynamic_tools` 标识，发现的工具携带同结构声明。宿主通过 PluginRegistry 的声明即可生成静态加载清单，不能硬编码排除 tool_search。

本轮新增插件宿主模块和 sidecar 各应用包 `__all__` 一并冻结，见 [覆盖清单](API_COVERAGE.md#插件对宿主开放的能力)。提示词内容及前缀不属于协议；宿主应使用任务记录、会话数据及公开服务。

## 静态资源声明与输入语义

行为插件必须声明 `category: ClassVar[Literal["strategy", "resource", "capability"]]`，并完整声明 `required_resources` / `optional_resources`。注册表返回允许访问的资源集合；加载时拒绝缺失的必需资源，运行时读取未声明资源直接失败。required_services 仍只从 manifest.requires 派生。资源键只说明宿主挂载，不是服务实现，也不触发自动创建或关闭。策略类别由 `category == "strategy"` 公开，内核不承担策略识别。

`extensions.run_request.require_identifier(value, name)` 用于不透明 ID（不改写标识）；`require_text(value, name)` 用于正文、路径文本、取消原因等非空白文本。两者均拒绝非字符串/纯空白并抛 InvalidArgumentError，保留原始 Unicode、空格和换行；不能把正文当作 ID 处理。插件开发可直接导入这两个函数，普通宿主使用对应公开操作即可。

自定义 LLMProvider 的 chat/stream 必须接受关键字 `context: ModelCallContext | None`；用途属于调用上下文，不是模型 API 请求参数。辅助服务继续接受 purpose，再构造该上下文传入供应方。新交互审批发起方须提供 ApprovalRequest.risk_level，不依赖通道推测风险。详见 [SDK](SDK.md)。
