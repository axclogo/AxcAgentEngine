# Deterministic Agent selection / 确定性 Agent 选择

Host import / 宿主唯一导入路径：`axc_agent_engine.sidecar.agent_selector`。

公开导出 / Exports: `AgentProfile`, `AgentSelection`, `AgentSelector`, `SelectionRequest`.

`core.py` owns the application data models and algorithms; `__init__.py` is the public export boundary. / `core.py` 归属应用数据与算法，`__init__.py` 是公开导出边界。

`AgentProfile.from_agent(agent, **overrides)` returns a profile; conversion errors propagate. `AgentSelector.register(profile, replace=True)` changes the in-memory catalog and raises `ValueError` for an empty name or a duplicate when replacement is disabled. `list_profiles()` returns the registered objects. `select(request)` returns ranked `AgentSelection` objects; `best(request)` returns one or `None` for an empty catalog. Capability mismatches reduce rank; they are not an authorization filter. No model, file or network operations occur.

这些接口只读取或修改宿主侧目录；返回资料仍是注册对象，不是隔离副本。选择结果不授予权限，不自动运行 Agent。

[Sidecar boundary / 边界](../README.md) · [SDK](../../../docs/SDK.md)
