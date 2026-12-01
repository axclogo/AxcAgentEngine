# 任务运行时

[English](README.md) · [文档目录](../../../docs/README.md) · [项目规范](../../../AGENTS.md)

可选的持久任务服务，用于 Agent 协作，负责需求版本、任务契约、租约、候选结果、独立验收、取消、
副作用核对与工作区结算。普通对话不要求安装此插件；它不实现外部标准 A2A 网络服务。

## 宿主接入

```python
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.plugins.task_runtime.plugin import task_runtime_plugin
from axc_agent_engine.plugins.task_runtime.contracts import TASKS

engine = create_agent_host(runtime_plugins=(task_runtime_plugin(resources),))
tasks = engine.capabilities.require(TASKS)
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

## 接口与注册

领域实现位于 `domain/`。公开接口位于 `contracts.py`、`models.py`、`ports.py`、`resources.py`、
`proposals.py` 和 `verification.py`，导入这些接口不会加载领域运行时。
`TASKS` 绑定 `TaskRuntimePort`；委派消费者使用 `DelegationPort`，不访问绑定、存储或验收器内部结构。
任务权限通过通用执行钩子接入，模型与工具运行时不导入任务实现。

[manifest.json](manifest.json) 的 `runtime` 入口发布 `tasks.runtime`，要求
`runtime.agent_lookup`、`runtime.react_loop_factory` 和 `runtime.tool_policy`。
宿主提供兼容服务即可；清单不安装依赖，不选择具体插件实现或宿主资源。

状态、需求变更、核对、验收证据、事务边界与工作区释放详见[任务运行时指南](../../../docs/TASK_RUNTIME.md)。
