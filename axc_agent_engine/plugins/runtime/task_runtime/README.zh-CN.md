# 任务运行时

[English](README.md) · [文档目录](../../../../docs/README.md) · [项目规范](../../../../AGENTS.md)

可选的持久任务服务，用于 Agent 协作，负责需求版本、任务契约、租约、候选结果、独立验收、取消、
副作用核对与工作区结算。普通对话不要求安装此插件；它不实现外部标准 A2A 网络服务。

## 宿主接入

```python
from axc_agent_engine.host import create_host, task_runtime_plugin

host = create_host(runtime_plugins=(task_runtime_plugin(resources),))
tasks = host.tasks
```

宿主显式提供 `TaskResources`，包含可信 scope、存储和独立验收器，必要时提供工作区适配器。
资源使用 Python 对象注入，不能放进 YAML。关闭时停止并收拢任务，宿主提供的存储仍由宿主管理；
缺少必需资源时明确报错。

## 任务与验收语义

- 需求版本与已提交契约不可变；子任务继承适用约束，不能扩张委派预算或权限。
  未决需求阻止执行，由宿主解决。
- `task_id` 标识逻辑工作，每次尝试有独立执行和会话身份。提交去重、状态版本与租约共同防止
  重复创建任务及旧执行者覆盖新状态。
- `ready → running → submitted → verifying → accepted` 区分执行与验收。Agent 的 `done` 或候选保存
  不代表任务成功；绑定需求版本的必需检查与依赖条件必须全部通过。
- 需求变更保留已接受的历史事实，但旧证据不能满足新版本；宿主显式提交替代契约。
  批次中某项失败不能抹去其他项的已完成事实。
- 等待超时、执行取消、外部效果分别记录。未知效果先核对再考虑重试；租约 fencing 不会自动停止
  已发出的外部请求，任务恢复也不直接续跑旧 Agent checkpoint。
- 产物与证据绑定不可变内容及来源。Schema、哈希、需求覆盖不能证明语义正确，
  业务行为与整体集成由宿主验收器检查。

任务状态与事件在同一事务提交；产物和 Agent checkpoint 使用独立存储边界，任务事务失败可能留下
孤儿产物。插件不提供自动产物 GC 或生产分布式存储服务。

根任务核对超过自身期限时抛出带任务标识的 `ExecutionTimeoutError`；尚未提交结论的运行持久记录为 `no_conclusion` 并保留错误。
回调吞掉到期取消后返回也不能算成功。供应方操作或清理自身的 `TimeoutError` 原样保留，不改报核对超时。

工作区创建成功但登记事务失败时，运行时释放本次未登记工作区；清理失败通过异常链保留原提交错误。
登记中取消会等待事务结论；成功登记的工作区仍保留，供宿主显式核对与释放。登记后的集成失败保留工作区和证据。

## 接口与注册

EO（Evaluator–Optimizer，评估—修正）在下一次合法尝试中提供此前已评估候选、完整验收反馈和产物字节，
供 ReAct/POR 据此修正。它复用现有 `max_attempts`、`wait_task` 和独立验收，不新增策略选择器。
反馈是受保护的参考材料，不授予旧产物提交权限；证据缺失或上下文超限直接失败。
完整用法与重启、取消及副作用边界见[EO 指南](../../../../docs/TASK_RUNTIME.md#eo评估修正闭环)。

领域实现位于 `domain/`。公开接口位于 `contracts.py`、`models.py`、`ports.py`、`resources.py`、
`proposals.py` 和 `verification.py`，导入这些接口不会加载领域运行时。
`TASKS` 绑定 `TaskRuntime`；委派消费者使用 `DelegationPort`，不访问绑定、存储或验收器内部结构。
任务权限通过通用执行钩子接入，模型与工具运行时不导入任务实现。

[manifest.json](manifest.json) 的 `runtime` 入口发布 `tasks.runtime`，要求
`runtime.agent_lookup`、`runtime.react_loop_factory` 和 `runtime.tool_policy`。
宿主提供兼容服务即可；清单不安装依赖，不选择具体插件实现或宿主资源。

状态、需求变更、核对、验收证据、事务边界与工作区释放详见[任务运行时指南](../../../../docs/TASK_RUNTIME.md)。

## 宿主入口

日常宿主构造、资源协议与运行操作只从 `axc_agent_engine.host` 导入；无需实现额外的插件专属宿主接口。此目录的运行时工厂和服务装配属于插件开发层，不是第二套宿主 API。任务接口使用 `host.tasks`，不直接构造领域运行时。

根任务未知写入异常不按异常类型筛选即时核对；execute_task 核对后仍抛原异常，记录变化也不替代异常。worker 对已持久化的 Agent 尝试失败继续处理其他任务，调度、持久化、验收、核对及清理故障仍停止。list_tasks(TaskQuery(...)) 返回只读 TaskPage，支持过滤和排除自身的任务 ID 游标。TaskResources.agent_resolver 可注入异步名称到 Agent 解析器，在提交、执行、核对时调用；一旦配置即为唯一来源，所有权仍归宿主。分页、取消与资源边界见任务指南。

任务模式 POR 在退出前负责关闭规划模型流和最后的 ReAct 流，宿主关闭会等待清理完成。中断的尝试保留工作区和结果待核对状态，宿主完成显式核对后再释放工作区。

取消 execute_task 等待者只停止等待；cancel_task 持久请求取消，Host.close 等待执行及清理结束。内部关闭在同一事务内核对当前 attempt/worker/fence 所有权并完成取消与结算；公开整数 expected_version 校验仍严格。已完成和 blocked 结论保留，旧所有者不能取消新尝试，重复取消不会再次打断清理。SQLite 操作确认取消前等待线程结束，存储与模型清理错误仍可观察。

Agent 失败已结算后若监控清理又失败，执行及关闭通过异常组共同报告两类错误，并保留原有持久结论。仅有 Agent 失败时仍保留原异常及 worker 隔离语义。

持久结论可能早于消费者清理和根核对完成；此时关闭仍报告原 Agent 错误，不将其替换为取消。正常运行时关闭可以取消自有 worker，但不会把 run_workers 本身标为被取消。显式取消 run_workers 调用者仍传播取消，真实存储与清理故障仍作为错误报告。

初始化及执行权限检查先验证当前所有者和租约，再识别已提交的取消。上下文和权限事务与取消竞争时正常停止，子任务同样遵守；无关的状态、上下文和所有权错误仍明确失败。宿主显式传 expected_version=None，直接原子取消当前任务，不先读取版本；终态及已请求取消原样返回。整数版本仍严格校验，该关键字仍必填，不存在的任务仍抛 TaskNotFoundError。执行收尾及协作关闭限制见[任务运行时指南](../../../../docs/TASK_RUNTIME.md#取消与副作用)：当前资源协议不保证统一期限内强制终止任意外部执行。
