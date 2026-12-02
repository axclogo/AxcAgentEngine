# 开发、测试与打包

[文档导航](README.md) · [Agent 必读与开发规范](../AGENTS.md)

## 开发环境

在仓库根目录使用 Python 3.11+ 创建虚拟环境并激活：

```bash
python -m pip install -e ".[all,dev]"
pre-commit install
```

`all` 包含 HTTP API、MCP、可选 Burr 和文索知识库集成，便于完整回归；文索依赖使用 PyPI 正式发行包，不以跳过可选用例代替验收。不需要的部署环境按[快速上手](GETTING_STARTED.md)选择依赖。

遵守 [AGENTS.md](../AGENTS.md) 的模块边界、代码规模、明确失败和资源归属规则。代码改动应覆盖实际行为与复现路径；文档调整遵守[文档规范](README.md#写什么删什么)，不生成过程报告；公开破坏性变更必须更新 CHANGELOG 和 MIGRATION。

## 按改动选择验证

| 改动范围 | 主要验证入口 |
| --- | --- |
| 内核、清单、依赖、作用域或清理 | `tests/kernel`、`tests/plugins/test_behavior_kernel.py` |
| 插件注册、元数据与公共声明 | `tests/plugins/test_manifest_registry.py`、`test_official_manifests.py`、`test_plugin_declarations.py` |
| Agent、会话、插话、恢复与分叉 | `tests/engine`、`tests/core`、`tests/runtime` |
| 工具、模型或存储 | `tests/tools`、`tests/llm`、`tests/storage` |
| 任务与规划 | `tests/tasks`、`tests/planning` |
| HTTP 接口 | `tests/api`，同时修改 [API 文档](API.md) |
| 文档 | `tests/docs` 实际执行快速开始与全部示例，本地文件与章节链接、示例导入、`tests/boundaries/test_plugin_layout.py`；完整示例实际运行 |

插件开发还应覆盖实际依赖、初始化/清理失败和资源所有权；参见[插件开发指南](PLUGIN_DEVELOPMENT.md)。修复缺陷保留对应回归，不为无行为变化的文案添加业务测试。

合并代码前运行项目门禁；MCP 集成测试需要本机回环端口：

```bash
python -m ruff check axc_agent_engine tests examples
python -m ruff format --check axc_agent_engine tests examples
python -m mypy axc_agent_engine
python -m pytest -q --cov=axc_agent_engine --cov-fail-under=95
make test-core-cov PYTHON=python
python -m compileall -q axc_agent_engine examples
```

全量覆盖率门槛是 95%，核心模块门槛是 98%，范围以 `Makefile` 为准。CI 在 Python 3.11、3.12、3.13 上执行检查；本地安装缺少可选依赖时出现的 skip 不代表对应集成已经验证。

## 整体流程验收

单测和覆盖率是必须通过的门禁，不能作为验收结论。`tests/acceptance/` 从公开入口装配真实插件与宿主，实际执行文件写入、HTTP、持久化和工作区操作；模型响应由确定性适配器提供，以稳定触发边界时序。执行需要本机回环端口及 Git。

```bash
python -m pytest tests/acceptance -q
```

对涉及的流程核对实际结果：注册和依赖是否生效；执行是否产生正确文件与记录；取消时哪些副作用已确认、哪些仍待核对；重建宿主后是否恢复而不重复写入；卸载和关闭是否先释放消费者，再销毁提供者；失败后的下一次合法运行是否成功。HTTP 流还要检查错误终态和上游连接关闭，不能只看状态码或 `[DONE]`。

流程中的正常问题、真实可到达的失败及临界条件必须修复并保留整链回归；假设性篡改内部状态不作为新增防御框架的理由。报告结果时说明运行入口、观察到的产物与边界，以及未实际接入的外部服务。受控模型验收不能冒充真实模型质量或宿主生产业务验收。

## 打包与独立安装验证

```bash
python -m build
python -m twine check --strict dist/*
```

核对 wheel 和 sdist 中的源码、`LICENSE`、`NOTICE`、`py.typed`，以及每个插件的清单和双语 README。不要把环境、缓存或测试日志打进发行包。版本信息以 `pyproject.toml` 和 `axc_agent_engine/_version.py` 为准。

为了避免源码目录掩盖漏打包问题，应在仓库之外安装 wheel 并运行示例。以下命令在仓库根目录执行；使用 `uv` 建立基础依赖与完整验证两个环境：

```sh
version=3.13
work=$(mktemp -d)
uv build --out-dir "$work/dist"
wheel=$(find "$work/dist" -name '*.whl')
uv venv --python "$version" "$work/base"
uv pip install --python "$work/base/bin/python" "$wheel"
uv venv --python "$version" "$work/verify"
uv pip install --python "$work/verify/bin/python" "${wheel}[all,dev]"
uv pip check --python "$work/base/bin/python"
uv pip check --python "$work/verify/bin/python"

mkdir "$work/check"
cp -R tests examples docs "$work/check"
cp pyproject.toml Makefile README.md AGENTS.md CHANGELOG.md LICENSE NOTICE "$work/check"
installed=$("$work/verify/bin/python" -Ic 'import axc_agent_engine as a; print(a.__path__[0])')
ln -s "$installed" "$work/check/axc_agent_engine"
(
  cd "$work/check"
  export BURR_TELEMETRY_ENABLED=false
  "$work/verify/bin/python" -m pytest -q
  "$work/base/bin/python" -I examples/09_live_input/run.py
  "$work/base/bin/python" -I examples/09_live_input/run.py --cancel
  "$work/base/bin/python" -I examples/09_live_input/run.py --fork
)
```

示例 10 通过上面的完整测试使用受控模型执行，不是独立离线脚本；手工连接真实模型时，在 `$work/check` 中配置模型环境变量后使用 `python -m examples.10_task_runtime.run`，不要用 `-I` 隐去示例包的导入路径。

分别将 `version` 设为 3.11、3.12、3.13，验证支持的版本。示例应核对终态及结果，不只检查进程退出码。真实模型调用需要宿主配置，离线回归不能替代宿主业务验收。

## 提交与发布

提交应描述具体问题、修改后的行为和实际验证结果。公共接口、依赖或配置改变时，同时修订对应指南、插件双语 README 和示例；已实现的独立需求稿在归并后删除。

发布前完成以上检查、[依赖与密钥审计](SECURITY.md#dependency-security)和宿主验收，由维护者确认发布。构建成功只说明产物可生成，不会自动授权打标签或上传包。

报告普通问题时给出 Python 与项目版本、最小复现、预期和实际行为；疑似漏洞使用[安全政策](SECURITY.md)指定的私密渠道。社区参与遵守[行为准则](CODE_OF_CONDUCT.md)。
