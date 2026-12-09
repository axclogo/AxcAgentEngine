# Agent 必读与开发规范

本文件是人和代码 Agent 修改本项目的统一入口。先读本文件、[文档规范](docs/README.md)和[架构](docs/ARCHITECTURE.md)，再读本次涉及的模块或插件文档。只阅读和修改与任务有关的部分。

This file is the shared entry point for contributors and coding agents. Read the documentation rules, architecture, and affected module or plugin guide before editing.

## 文档归属

- 根目录说明文档保留 `README.md`、`AGENTS.md` 和用户明确要求的 `CHANGELOG.md`。`LICENSE`、`NOTICE` 是法律文件；构建配置和代码目录不受此限制。
- 项目 README 约七成说明解决的问题、适用场景与价值，三成概括功能和提供入口。API、代码、参数、安装步骤放 `docs/`。
- `docs/README.md` 是文档索引与维护规范。每个主题有一个主要文档；其他页面引用它，不维护第二份同样内容。
- 插件独占目录，必带中英文 README，说明用途、依赖、接口、配置、资源归属及失败条件；完整通用开发方法放 `docs/PLUGIN_DEVELOPMENT.md`。
- 需求实现后，将有效需求、使用方法和边界直接修订进对应模块或插件文档，然后删除需求稿。未实现内容不得写成已有能力。
- `CHANGELOG.md` 记录发布范围的行为变化，`docs/MIGRATION.md` 逐条记录旧接口到新接口的升级方法。除此之外不新增实施进度、完成总结或累计测试结果文档；结果在当次交付中说明。
- 文档调整要修正相对链接与示例导入。仅文档变更验证链接、代码示例和必要的文档边界检查，不为此重跑无关业务测试。

Root documentation is limited to the project README, this guide and the explicitly required CHANGELOG. Keep detailed documentation in `docs/`, plugin-specific contracts beside each plugin, and consolidate implemented requirements into their owning guide. Delete completed requirement drafts. Keep release-level changes and migration instructions in their designated guides; do not create progress reports.

## 改动范围

禁止过度防御和过度设计。新增抽象、状态与检查必须对应实际职责、有效输入契约或已复现的问题；优先复用已有机制，删除重复逻辑，不为假设性篡改和未提出的未来需求增加框架。

Avoid overengineering and excessive defensive code. Each abstraction, state record and check needs a present responsibility, a real input contract or a reproduced failure. Reuse existing mechanisms and remove duplication.

## 1. Code Quality

谨记：代码是负债，功能才是价值。禁止垃圾、临时、遗留、废弃、重复的代码进入项目。

Remember: code is liability, functionality is value. Do not introduce junk, temporary, legacy, dead, or duplicated code.

代码应在不牺牲阅读性、扩展性、健壮性的前提下尽可能精简。不要为了少写几行代码牺牲结构清晰度，也不要为了抽象而引入没有实际价值的复杂层。

Code should stay as concise as possible without sacrificing readability, extensibility, or robustness. Do not trade clear structure for fewer lines, and do not add abstractions that do not remove real complexity.

代码注释必须使用英中双语。注释只解释必要的设计意图、边界、复杂逻辑或非显而易见的行为，禁止写重复代码字面含义的空注释。

Code comments must be bilingual in English and Chinese. Comments should explain design intent, boundaries, complex logic, or non-obvious behavior only. Do not add empty comments that merely restate the code.

### Python Coding Standard

- 代码紧凑；方法之间保留 1 个空行，类之间保留 1 个空行；每行不超过 120 字符；使用 Tab 缩进。
- Keep code compact. Use one blank line between methods and one blank line between classes. Keep lines at or below 120 characters. Use Tab indentation.

- 注释保持简洁单行，格式为 `"""简洁描述"""`；行内注释放在代码末尾。
- Keep comments short and single-line, using `"""Concise description"""`. Put inline comments at the end of the code line.

- 命名规则：变量和函数使用小写下划线，类名使用驼峰，常量使用全大写，私有成员使用单下划线前缀。
- Naming: variables and functions use lower_snake_case, classes use PascalCase, constants use UPPER_CASE, and private members use a single leading underscore.

- 导入顺序：标准库、第三方库、本地模块；各组之间用一个空行分隔。
- Import order: standard library, third-party libraries, local modules. Separate groups with one blank line.

- 函数不超过 50 行，参数不超过 5 个，异常捕获必须使用具体异常类型。
- Functions must stay within 50 lines, accept no more than 5 parameters, and catch specific exception types.

- 优先使用 f-string；布尔判断直接写 `if items:`，不要写冗余比较。
- Prefer f-strings. Use direct boolean checks such as `if items:` instead of redundant comparisons.

## 2. Failure Policy

禁止为配置错误、运行错误、流程错误等致命错误做任何形式的兜底、降级、静默跳过或继续运行。

Do not add any fallback, degradation, silent skip, or forced continuation for fatal configuration errors, runtime errors, or workflow errors.

配置错就直接报错；资源缺失就直接报错；插件加载失败就直接报错；插件依赖缺失就直接报错；插件 hook 出错就直接报错。

Invalid configuration must fail directly. Missing resources must fail directly. Plugin load failures must fail directly. Missing plugin dependencies must fail directly. Plugin hook failures must fail directly.

引擎不为任何宿主的错误使用买单，不通过兜底、兼容错误写法、自动修正错误输入来掩盖问题；宿主用错就直接崩溃或报错。

The engine must not pay for any host misuse. Do not hide host errors through fallbacks, compatibility with invalid patterns, or automatic correction of invalid input. If the host uses the engine incorrectly, fail or raise directly.

允许存在显式、用户可见、语义清晰的策略，例如用户主动配置的 fallback model、工具 retry policy、检索链内部明确的排序/召回策略。它们不能掩盖配置错误或致命运行错误。

Explicit, user-visible, semantically clear strategies are allowed, such as a user-configured fallback model, a tool retry policy, or a deliberate retrieval ranking/recall strategy. They must not hide configuration errors or fatal runtime failures.

上报错误后，必须先核实是否确实为 bug；确认是 bug 后，修复必须补齐对应测试用例，覆盖复现路径和修复后的正确行为。

After an error is reported, first verify whether it is a real bug. Once confirmed, the fix must include matching tests that cover the reproduction path and the corrected behavior.

## 流程验收

测试用例必须运行，但通过测试不等于通过验收。涉及运行流程的变更必须从公开宿主入口完成装配、执行、关闭或恢复，核对实际文件、持久化记录、终态和资源释放。覆盖正常流程以及实际可到达的失败、取消、边界与重启路径；修复复现问题后重跑整条链，不能只验证局部函数。

Tests are mandatory but do not replace acceptance. Exercise affected flows through public host APIs from composition to execution, shutdown or recovery. Verify actual artifacts, persisted records, terminal outcomes and released resources. Cover reachable failure, cancellation, boundary and restart paths, then replay the whole flow after fixing reproduced failures.

离线模型可用于确定性地触发时序与工具请求，但必须说明验证边界；不能据此声称已验收真实模型推理质量或宿主生产业务。不为理论上可构造、实际流程基本不可达的情况添加防御框架。

Deterministic model adapters may trigger timing and tool requests, but their evidence does not establish live-model reasoning quality or production business acceptance. Do not add defensive frameworks for artificial states outside reachable flows.

## 3. Module Boundaries

引擎每个模块的职责边界必须绝对清晰，禁止把宿主、引擎、插件、Agent YAML 的职责混在一起。

Every engine module must have a clear responsibility boundary. Do not mix host, engine, plugin, and Agent YAML responsibilities.

`kernel/` 只负责插件生命周期、声明依赖、服务注入、事件通信与作用域清理；不得依赖 Agent、任务、模型、工具、规划或持久化实现。基础能力由插件提供，默认组合放在 `bundles/`。显式注入自定义内核时，缺少服务必须直接报错。

`kernel/` owns plugin lifecycle, declared dependencies, service injection, events and scoped cleanup only. It must not depend on Agent, task, model, tool, planning or persistence implementations. Plugins provide runtime capabilities; `bundles/` selects default compositions. Explicit custom kernels must fail on missing services.

`plugins/` 允许任意层级分类，一插件一个实际插件目录，以该目录的 `manifest.json` 为边界。只有实际插件目录必须包含 `manifest.json`、`plugin.py`、`__init__.py`、英文 `README.md` 和中文 `README.zh-CN.md`；分类目录只是组织代码的命名空间，不要求伪造清单、入口或插件说明，也不自动加载子目录。当前官方实现分布在 `plugins/runtime/`、`plugins/general/`、`plugins/media/`、`plugins/video/` 和 `plugins/game/` 的各职责分类中；不为未实现的能力创建占位插件。

`plugins/` permits arbitrary category depth. A real plugin is the directory owning its `manifest.json`; that directory must include `plugin.py`, `__init__.py` and bilingual READMEs. Category directories are namespaces, not plugins or automatic child loaders. Keep configuration schemas and static declarations with the owning plugin, shared contracts in `extensions/`, and pure shared helpers in `plugin_support/`.

清单包 ID、入口 ID、服务 ID 与 Python 模块路径/分类层级独立。移动目录不改 ID、YAML 中的插件键或依赖关系。开发检查可递归发现清单，并按最近的清单归属判断源码所属插件；不得按固定目录深度或末级目录名推断插件身份。运行时始终显式 import、注册和装配，不把开发扫描变成自动插件加载。

Manifest package IDs, entry IDs and service IDs are independent of module paths and category depth. Development checks may recursively locate manifests and assign source files to their nearest manifest; runtime composition still explicitly imports and registers selected implementations. A category does not imply inheritance, service dependencies or subplugin activation.

插件注册必须统一解析清单；包 ID、注册入口 ID、名称、说明、版本、插件依赖、提供和需要的接口均必填。方向与依赖只能来自清单，Python `services` 只绑定类型契约。禁止重复可写元数据、自动导入实现、默认补齐缺失字段或绕过校验。接口破坏性变更需新服务 ID。

Plugin registration must use the shared manifest parser. Package and entry IDs, name, description, version, plugin dependencies, provided and required interfaces are mandatory. The manifest owns dependency direction; Python `services` only binds typed contracts. Duplicated mutable metadata, automatic implementation imports, missing-field defaults and validation bypasses are forbidden. Breaking interfaces need new service IDs.

根包只导出通用基座；Agent、模型、会话、工具、工作流、任务和策略的具体实现均归插件。`extensions/` 和 `plugin_support/` 不得导入插件实现、适配器或默认组合，类型检查导入同样受约束。插件间仅可引用明确公开的契约，服务实现通过作用域取得。

The root exports only the generic foundation. Agent, model, session, tool, workflow, task and strategy implementations belong to plugins. `extensions/` and `plugin_support/` must not import plugin implementations, adapters or default bundles, including type-checking imports. Cross-plugin references may only use explicit public contracts; implementations are resolved through scopes.

插件间可以通过声明依赖和公开服务契约合作，禁止循环依赖、访问其他插件私有实现或让内核反向依赖插件。插件关闭必须撤销自己注册的服务、监听和副作用；仍被依赖的服务禁止卸载。宿主注入的外部资源仍由宿主拥有，不得擅自关闭。

Plugins may cooperate through declared dependencies and public service contracts. Cycles, private implementation access and reverse dependencies from the kernel are forbidden. Closing a plugin must revoke its services, listeners and owned effects. Services with active dependants cannot be unloaded. Externally injected resources remain host-owned and must not be closed without an ownership contract.

引擎负责向宿主要运行所需资源，并把资源以明确入口注入运行实例。引擎不应该伪造外部资源，也不应该在资源缺失时偷偷替换成别的实现。

The engine is responsible for requesting required runtime resources from the host and injecting them through explicit instance-level entry points. The engine must not fake external resources or secretly replace missing resources with other implementations.

插件提供基础运行能力或增强 Agent 能力。插件可以组织模型调用、工具、会话、工作流、上下文、策略、检索与任务协作，但不能接管宿主凭据、模型配置或外部持久化资源的所有权。

Plugins provide base runtime services or enhance Agent capability. They may organize model calls, tools, sessions, workflows, context, strategies, retrieval and tasks, but must not assume ownership of host credentials, model configuration or external persistence resources.

长期服务消费者必须使用自身子作用域取得服务并在关闭时释放借用；根作用域的宿主临时查询不作为长期依赖。后台任务用 `before_close` 停止，资源用 `defer` 销毁。顺序必须是停止入口和后台工作、关闭消费者、最后销毁服务。

Long-lived service consumers must use their own child scope and release borrowed services on close. Temporary root lookups do not pin providers. Register background-work stoppage through `before_close` and disposal through `defer`. Stop admission and background work before closing consumers, then destroy services.

Agent YAML 只负责声明配置参数。YAML 不承载运行期对象，不表达宿主资源实例，不通过 overrides 或字符串路径伪装资源注入。

Agent YAML is only for declaring configuration parameters. YAML must not carry runtime objects, host resource instances, or fake resource injection through overrides or string paths.

官方预设插件必须保持轻量、边界清晰，禁止植入网络请求、模型 key 管理、外部服务客户端等臃肿模块。第三方宿主插件可以自行决定是否接入这些能力，但不能反向污染官方插件边界。

Official built-in plugins must stay lightweight with clear boundaries. They must not embed bulky modules such as network requests, model key management, or external service clients. Third-party host plugins may choose to integrate those capabilities, but must not push that boundary back into official plugins.

## 宿主公开接口

引擎日常使用接口从 `axc_agent_engine.host` 导入；插件专属宿主能力从 `plugins/<分类路径>/<插件目录>/host.py` 显式 `__all__` 导入，sidecar 从各应用包 `__init__` 导入，完整冻结范围见 `docs/API_COVERAGE.md`。主门面已有导出不得在插件 host 重复公开；提示词文本不属于宿主接口。插件 host 的 `__all__` 只声明宿主使用边界，不自动授权其他插件直连其实现；跨插件仍使用独立声明的公共契约与清单服务依赖。内核与插件开发契约单独说明。公开名称、签名、返回类型、默认值和异常约定已冻结；冻结期间仅可修改保持这些契约的内部实现。只有用户明确解除冻结后才能改动对外接口，并须逐条修订 `docs/MIGRATION.md` 和 `CHANGELOG.md`，删除旧接口而不保留别名或兼容路径。本次正式版本为 4.0.2；版本调整不构成对其余冻结接口的修改授权。

Hosts import ordinary usage APIs from `axc_agent_engine.host`. Document plugin/kernel contracts separately. Public names, signatures, return types, defaults and exceptions are frozen. Internal changes must preserve these contracts. Only an explicit user decision to reopen the API permits external changes; record them in MIGRATION and CHANGELOG and remove old APIs without aliases. This release is 4.0.2; changing its version does not reopen other frozen APIs.
