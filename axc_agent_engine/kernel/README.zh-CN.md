# 插件基座

[English](README.md)

本目录是通用插件基础设施，不是具体 Agent 插件。不理解模型、任务、会话、工具、YAML 或宿主凭据。
产品能力由组合层明确装配，底座不自动选择默认实现。

## 公共契约

- `ServiceKey[T](name, expected_type=None)`：稳定服务名称及可选运行时类型校验。
- `load_manifest(path, entrypoint)`、`parse_manifest(mapping_or_json, entrypoint)`：统一验证清单元数据。
- `Plugin(manifest, setup, services=())`：把选定入口的清单绑定到初始化代码和类型化服务键。
- `resolve_interfaces(manifest, services)`：注册表复用的同一套接口绑定校验。
- `Kernel.mount_sync(plugins)`：同步装配；`await Kernel.mount(plugins)` 同时支持异步初始化。
- `Kernel.require(key)` 或 `kernel.scope.require(key)`：取得已发布服务。
- `await Kernel.unmount(name)`：若仍有依赖方，包括子基座中的依赖方，拒绝卸载。
- `await Kernel.close()`：先停止插件后台工作，再关闭子作用域，按逆依赖顺序关闭插件，最后释放根资源。

初始化收到 `Scope`，只能发布已声明服务、读取已声明依赖或自身服务，必须返回 `None`。
服务缺失、依赖环、重复服务、类型不匹配直接失败。无依赖关系的插件保留组合中的先后顺序。

每个插件包只有一个 `manifest.json`。一个包可提供多个入口，共享包信息，分别声明运行时与行为接口。
ID、中英文显示名和用途说明必须明确填写，内核不会自动补造。

```json
{
  "schema_version": 1,
  "id": "example_label",
  "name": "示例标签",
  "name_en": "Example label",
  "description": "向示例应用提供标签服务。",
  "description_en": "Publishes the label used by the example application.",
  "version": "1.0.0",
  "entrypoints": {
    "runtime": {
      "id": "example_label.runtime",
      "dependencies": [],
      "provides": ["example.label"],
      "requires": []
    }
  }
}
```

```python
from axc_agent_engine.kernel import Kernel, Plugin, ServiceKey, load_manifest

label = ServiceKey[str]("example.label", str)
manifest = load_manifest("manifest.json", "runtime")
kernel = Kernel()
kernel.mount_sync(
	[
		Plugin(manifest, lambda scope: scope.provide(label, "ready"), services=(label,)),
	]
)
assert kernel.require(label) == "ready"
await kernel.close()
```

`PluginManifest.package_id` 是包 ID，`id` 是选中入口的 ID；`name`、`name_en`、`description`、
`description_en`、`version`、`schema_version`、`entrypoint` 保存其元信息。`dependencies`、`provides`、`requires` 是不可变 ID 元组。
基座使用入口 ID 激活和卸载。`dependencies` 是同一基座内的硬插件 ID 依赖；需要替换实现时应优先声明
`requires` 接口 ID，它可从父作用域取得。`services` 必须恰好把清单的提供与依赖接口全集绑定为 Python
`ServiceKey`，方向只由清单确定；遗漏、额外或重复的绑定都会失败。

目前 `schema_version` 严格为整数 `1`；插件 `version` 为 `1.2.3` 这样的三个非负整数，不允许前导零和预发布后缀。
当前没有接口版本协商：接口按 ID 与类型化 `ServiceKey` 契约匹配，不兼容的接口应使用新 ID。
未知字段、重复 JSON 键、非法或重复 ID、重复入口 ID 和自身依赖均被拒绝。解析过程不导入模块、不执行清单中的路径。
注册表和基座共用这套解析与绑定校验，不保留另一套独立的身份、依赖或接口声明来源。

## 资源归属与事件

`kernel.child()` 创建子基座，`scope.child()` 创建资源作用域。子作用域能看到父服务，并可在本地覆盖；
父和兄弟作用域看不到子服务。关闭子作用域不会移除父注册。
子作用域读取父服务后，会阻止提供者卸载，直到子作用域关闭；插件创建的子作用域继承声明的依赖边界。
获取资源后立即通过 `scope.defer(cleanup)` 登记清理。清理可同步或异步，失败后应允许重试。
`Scope(parent)` 与 `parent.child()` 具有相同的父持有关系和依赖边界。
子作用域成功关闭后会解除父作用域的持有登记；关闭失败时保留登记，供父作用域继续回收和重试。

通过 `scope.before_close(callback)` 登记停止生产者和后台工作者的操作。基座先按插件逆序执行这些操作，
保持服务可用，再关闭消费者作用域，最后销毁服务提供者。`await scope.quiesce()` 可单独执行第一阶段；
失败动作保留重试，并阻止继续销毁。普通 `scope.close()` 也先执行该阶段。
停止阶段开始后，作用域拒绝新子作用域、注册与事件分发；清理期间仍可通过 `require` 读取服务，直到释放成功。
`scope.quiesce()` 只停止该作用域，`kernel.close()` 负责整个基座的关闭顺序。
长期消费者应使用子作用域读取服务，以跟踪借用的提供者；通过基座根作用域读取本地服务属于宿主访问，
不会单独阻止卸载该本地提供者。

```python
def setup(scope):
	scope.before_close(worker.stop)  # Stop production first. 先停止产生新工作。
	scope.defer(worker.dispose)  # Dispose after consumers. 消费者关闭后再释放资源。
```

示例中的 `worker` 由插件拥有。停止工作时应保留消费者清理所需的资源；注册外部宿主资源不会转移其所有权。

`scope.on(name, handler)` 注册有归属的监听器。`emit` 逐个等待；`parallel` 并行运行，失败时取消并等待
其他监听器；`transform` 把每个监听器返回的值传给下一个。错误全部传播，这些模式是明确契约，不互相兜底。
子作用域分发会调用父监听器，父分发不会进入子监听器。

## 失败与取消

异步装配按批次回滚：初始化或服务发布失败，立即撤销该批服务，再等待逆序清理。原有插件保留。
清理失败会保留失败的清理动作供 `close()` 重试，并同时报告初始化和清理错误。
回滚清理仍可读取本作用域已发布或已借用的服务；这些已撤销服务不会再暴露给新消费者。
清理失败的作用域会继续持有借用关系，恢复成功前不能提前卸载其服务提供者。
取消 `mount()` 也会回滚本批插件，即使初始化吞掉取消并返回。初始化取消清理若抛异常，
该原始错误直接传播；回滚也失败时同时报告两类错误，并保留资源供后续 `close()` 重试。

同步初始化无法等待异步清理。`mount_sync` 失败时立即撤销本批服务，并保留待清理作用域；所有者必须
随后 `await close()`。存在待清理资源时拒绝继续加载。构造函数不得自行驱动事件循环；
涉及异步资源的初始化优先使用异步装配。

宿主组合层把同步 Host 初始化失败包装为 `axc_agent_engine.bundles.errors.RuntimeInitializationError`。
异常的 `original` 保存原始错误，`kernel` 保存待回收基座；宿主必须 `await error.close()`，清理失败后可重试。
这是基座之外的组合层契约。直接调用 `mount_sync` 时仍抛出原始错误，由调用方保留并关闭自己创建的基座。
取消和其他进程控制异常保留原类型，组合层把清理句柄附在 `error.runtime_initialization`；宿主可先等待
该句柄的 `close()` 完成，再继续传播原异常。

关闭流程不会因调用者取消而丢失清理工作；并发关闭共享同一个释放过程。失败的卸载保留服务供清理和重试，
但拒绝新插件依赖正在关闭的提供者。
清理回调若等待自己的作用域或基座关闭，会明确报错，避免等待自身导致死锁；修正后可重试失败的清理动作。

## 验证

运行 `.venv/bin/python -m pytest tests/kernel -q --no-cov`。回归覆盖依赖图、类型与发布契约、
作用域隔离、监听器归属、失败回滚、取消与清理重试。
