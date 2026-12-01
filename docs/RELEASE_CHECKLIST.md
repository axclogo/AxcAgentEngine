# Release checklist · 3.4.0

本清单用于 3.4.0 本地候选版本验收。宿主对接通过前不打 tag、不上传包。

声明接口、全部内置工具与能力清单见 [PLUGIN_DECLARATIONS.md](PLUGIN_DECLARATIONS.md)。

## 架构修正与复查 · 2026-12-01

本轮修正普通运行及宿主操作的关闭归属、重复 Agent 名称、插件回滚与清理错误传播、
工具 schema 预算、辅助模型调用计费、严格 POR 观察及原子重规划、失败子任务纠错、任务存储读写隔离与索引分页。
Python 3.11 核对任务取消/超时后的清理异常也已修正；依赖执行失败保留原始错误，消费任务继续 blocked。

引擎通过策略和资源契约工作，不导入具体 builtin/strategy 插件或 planning 实现；
新增 AST 边界回归防止反向依赖。宿主显式注册并启用策略，插件自行声明配置与独占宿主操作。
测试宿主的便捷装配保留在 `tests/host.py`，不进入生产引擎。

### 拆分后复查修正 · 2026-12-01

- 修复图写入先校验、仿真策略缺失与假值资源替换；拒绝路径断言存储无副作用。
- 工具通过显式超时契约工作，移除引擎对 `wait_task` 名称的特殊处理。
- 致命工具异常直接传播；实际期限到期与底层存储超时分开处理，未知写入保持不可恢复状态。
- `ExecutionPorts` 表达宿主端口，禁止注入引擎内部运行服务；删除无用资源字段和原样参数重建。
- 记忆提取回调使用明确的同步/异步类型契约；新增 25 个回归场景。
- Python 3.13 源码完整回归：2798 passed / 2 skipped；跳过项为可选 Burr。
- 完整覆盖率回归同样通过，行覆盖率 97.58%，达到 CI 的 95% 门禁。
- Ruff lint/format、mypy（297 个源文件）、compileall、函数规模与插件依赖门禁通过。
- 本轮未重建 wheel 或重跑 Python 3.11/3.12；下方安装包验收属于前轮记录。

### 职责拆分验证（复查修正前） · 2026-12-01

| 环境 | 测试结果 | 行覆盖率 |
| --- | --- | --- |
| Python 3.13.15 当前源码 | 2773 passed / 2 skipped | 97.58% |
| Python 3.11.16 独立 wheel，all/dev | 2775 passed | 97.59% |
| Python 3.12.14 独立 wheel，all/dev | 2775 passed | 97.59% |
| Python 3.13.15 核心集合 | 1659 passed / 2 skipped | 98.06% |

- 21 个超长函数、47 个宽接口均清零；两个全源码 AST 门禁通过，具体插件依赖边界保持通过。
- 新增 27 个回归场景；两个源码跳过项为可选 Burr，独立 all/dev 安装均完整执行。
- Ruff lint/format、mypy（297 个源文件）、compileall、`git diff --check` 通过。
- 工具及插件配置 Schema 与拆分前安装包逐项比较一致；公开 Python 签名按迁移文档调整。
- wheel/sdist 构建、`twine check --strict` 通过；wheel Python 文件与已测试源码逐字节一致。
- 基础安装示例 09 的继续执行和取消分支通过，三个隔离环境的依赖检查通过。
- 每次全量测试各有一条上游 Starlette/httpx 弃用提示。远端 CI、真实宿主验收、漏洞及密钥审计
  不在本轮重新执行范围内；没有发布包或打标签。

### 前轮架构修正验证（职责拆分前）

| 环境 | 测试结果 | 行覆盖率 |
| --- | --- | --- |
| Python 3.13.15 当前源码 | 2746 passed / 2 skipped | 97.53% |
| Python 3.11.16 独立 wheel，all/dev | 2748 passed | 97.54% |
| Python 3.12.14 独立 wheel，all/dev | 2748 passed | 97.54% |
| Python 3.13.15 核心集合 | 1645 passed / 2 skipped | 98.06% |

- 源码环境的两个跳过项为未安装可选 Burr；3.11/3.12 的 all/dev 环境完整执行这两个用例。
- Ruff lint/format、mypy（296 个源文件，无全局错误类别屏蔽）、`git diff --check` 通过。
- wheel/sdist 构建及 `twine check --strict` 通过；wheel 的全部 Python 文件与源码逐字节一致。
- 独立基础安装通过示例 09 的继续执行与取消分支；三个隔离环境的依赖一致性检查通过。
- 回归覆盖关闭并发/取消/重试、初始化与清理双重失败、非法 POR 协议、重规划原子性、
  子任务失败替代、跨运行用量隔离、schema 超预算、只读事务及状态/事件游标边界。
- 全量测试各有一条上游 Starlette/httpx 弃用提示。本轮未重新执行真实模型成功率实验、依赖漏洞审计或密钥扫描。
- CI 已配置 Python 3.11–3.13 矩阵，但尚未取得远端执行结果；这些数字来自本地验收。

### 接口迁移

- 移除 `runtime.routing`；使用 `runtime.strategy` 选择已启用策略，POR 模式放在 `plugins.por.mode`。
- 通用工具制品使用根包导出的 `ToolArtifactRef`；任务证据继续使用 `tasks.ArtifactRef`。
- `AgentInfo.routing_mode` 改为 `strategy`；策略只使用公开 `StrategyRuntime` 接口。
- 自定义任务存储增加 `read` 和 `select_tasks`，读取事务必须拒绝写入；状态分页使用排他任务 ID 游标。
- 辅助模型必须实现返回 `LLMResponse` 的 `chat`；插件不再通过只返回字符串的 `ask` 绕过用量与 hook。
- 异步环境中的插件加载使用带回滚所有者的 `AgentTemplate`，不直接调用同步 `load_plugins`。

### 职责拆分复查 · 2026-12-01

此前记录的 21 个超长函数和 47 个参数过多接口已完成职责拆分：当前全源码 AST 检查均为 0。
函数行数包含声明和嵌套实现，参数计入 keyword-only、排除 `self/cls`。新增回归门禁不设历史豁免。
本轮新增 27 个回归场景，覆盖显式签名、共享资源隔离、假值资源、请求快照、工具选项、
Schema 与处理器归属、SSE 断连/终止/用量、制品生命周期以及仿真取消和异常传播。

接口迁移详见 [PLUGIN_DEVELOPMENT.md](PLUGIN_DEVELOPMENT.md#typed-host-and-plugin-interfaces--2026-12-01)。
代码中的资源对象保持类型化，未通过 `**kwargs`、参数字典或忽略规则绕过规范。

## 历史实现验收记录 · 2026-11-30

以下记录来自结果提交与协作纠错实现的验收，不是本轮文档修订重新执行的测试：

- 全量 2456 passed / 2 skipped，覆盖率 97.49%；核心 1419 passed / 2 skipped，覆盖率 98.10%。
- Ruff 与 mypy（289 个源文件）通过；WebUI A2A 接入回归 44 项通过，包括原压缩回归。
- deepseek-flash 连跑 20 次，19 次根任务 accepted（本烟测样本 95%）。成功交付另经独立 Python 子进程检查 4 组输入。
- 第 3 次失败：子任务把引用仅放进业务 output，顶层 artifacts 为空，独立 python_function 验收拒绝。
  已有写入使子任务进入 blocked；父任务试图替代 blocked 分支被拒绝，最终达到 12 轮上限。
  这是严格拒绝下的模型交付/处置失败，不记为成功；当前机制不自动 resolve blocked。
- 同一尝试修正错误及合法失败分支替代有确定性实际请求测试覆盖；这批真实成功运行未触发格式纠错，
  不能把它们当作真实模型纠错能力的测量。20 次简单烟测不是任意项目 95% 成功率或零信息损失证明。

后续文档修订不改变上述验证范围；当前候选仍未发布。以下较早记录只对应当时源码或构建产物。

## 3.4.0 本地源码验收 · 2026-11-27

- Python 3.13.15：全量 2005 passed / 2 skipped，覆盖率 97.53%，95% 门禁返回 0。
- `make test-core-cov`：946 passed / 2 skipped，覆盖率 98.04%，98% 门禁返回 0。
- Ruff lint、format check、mypy（255 个源文件）、`git diff --check` 均通过。
- 两个跳过项均为未安装可选 Burr 的工作流用例；全量测试有一条上游 Starlette/httpx 弃用提示。
- 本轮未构建发布包、未上传包索引、未打 tag；宿主本地对接验收仍待执行。

## 行为验收

2026-11-28 A2A 复审：全量 2180 passed / 2 skipped、覆盖率 97.39%；核心 1164 passed / 2 skipped、
覆盖率 98.09%。Ruff、格式检查、mypy（280 个源文件）和 compileall 通过，新增 37 项复审回归场景。
详细问题、修复和构建结果见 [A2A_TASK_RUNTIME_DESIGN.md](../A2A_TASK_RUNTIME_DESIGN.md#全面复审与修复记录--2026-11-28)。

| 交付项 | 可复现的检查 |
| --- | --- |
| 插件静态声明 | `tests/plugins/test_plugin_declarations.py` 校验全部内置插件默认工具、配置开关、MCP 动态标记、无实例化查询、空显示名拒绝，以及复用加载器的依赖排序与错误。 |
| 会话隔离 | `tests/engine/test_live_input.py` 用实际模型请求检查 A/B 会话并发、交替恢复和匿名调用。压缩插件用例覆盖挂载索引的归属，边界存储用例覆盖旧键与含分隔符的键。 |
| 插话及回执 | 官方 ReAct、POR 自动模式和示例第三方循环共用 FIFO、幂等和所有者检查。覆盖队列上限、落盘失败、终止钩子、在途并行工具、取消、运行 ID 冲突与父子运行。 |
| 中断恢复 | 子进程分别在接收确认后、历史写入后主动退出，宿主从磁盘快照恢复。写工具已产生副作用时取消，检查未知调用被拦截、已落盘步骤可继续以及外部写入计数。 |
| 恢复边界 | 本次新增用例验证已完成运行重复恢复、会话已有后续消息、补充输入，以及并行工具结果部分缺失。旧 wheel 的测试数字不含这批改动。 |
| POR 实时进度 | 阻塞模型证明宿主可在步骤完成前收到开始事件。并行快步骤在慢步骤结束前交付结果。补充消息仅触发剩余工作重规划，关闭流回收在途任务。 |
| 循环插件 | 示例 01–07 显式注册并选择官方 POR 自动模式。示例 08 通过 YAML 切换第三方循环。策略接口、状态版本和旧快照迁移有独立契约测试。 |
| 本地命令与工作区文件 | 验证取消和超时后子进程释放资源、大日志按制品读取、精确编辑保留字节、过期版本拒写，以及只读代码搜索的工作区边界。 |
| 第三方模块 | 实际 stdio 子进程与本地 SSE、Streamable HTTP 服务验证官方 MCP SDK。基础安装与扩展安装均默认使用内存工作流，Burr 由宿主显式选择。基础安装能运行本地知识检索并恢复旧快照。 |
| 文档与依赖 | 中英文 README、插件规范和示例 09 记录投递、回执、取消、持久化与迁移。工具参数校验子集已列明。MCP 自写传输、未使用的 FAISS extra 和双语占位说明已清理。 |

## 从安装包复验

构建需要 Python 3.11、3.12 或 3.13。以下命令在仓库根目录执行，以 3.13 为例，将 `v` 分别换成 `3.11`、`3.12`、`3.13`。模型测试使用离线夹具，MCP 集成测试需要绑定本机回环端口。工作目录与 wheel 分离可以发现源码树掩盖的打包问题。

```sh
v=3.13
work=$(mktemp -d)
uv build --out-dir "$work/dist"
wheel=$(find "$work/dist" -name '*.whl')
uv venv --python "$v" "$work/base"
uv pip install --python "$work/base/bin/python" "$wheel"
uv venv --python "$v" "$work/verify"
uv pip install --python "$work/verify/bin/python" "${wheel}[all,dev]"
uv pip check --python "$work/base/bin/python"
uv pip check --python "$work/verify/bin/python"
"$work/verify/bin/twine" check --strict "$work/dist"/*.whl "$work/dist"/*.tar.gz

mkdir "$work/check"
cp -R tests examples docs "$work/check"
cp pyproject.toml Makefile *.md llms.txt LICENSE NOTICE "$work/check"
installed=$("$work/verify/bin/python" -Ic 'import axc_agent_engine as a; print(a.__path__[0])')
ln -s "$installed" "$work/check/axc_agent_engine"
(
  cd "$work/check"
  export BURR_TELEMETRY_ENABLED=false
  "$work/verify/bin/python" -m pytest -q --cov=axc_agent_engine --cov-fail-under=95
  make test-core-cov PYTHON="$work/verify/bin/python"
  "$work/base/bin/python" -I examples/09_live_input/run.py
  "$work/base/bin/python" -I examples/09_live_input/run.py --cancel
)
```

## 发布检查

- [x] `pyproject.toml`、`_version.py`、API 元数据和 CHANGELOG 使用候选版本号。
- [ ] 全套测试覆盖率门槛 95%，核心门槛 98%。源码通过 Ruff 检查与格式校验、mypy、compileall 和本地 pre-commit hooks。
- [ ] wheel 和 sdist 通过 `twine check --strict`。两者包含 LICENSE、NOTICE 和 py.typed，产物内容检查覆盖缓存、环境目录及日志。
- [ ] 复核 SECURITY.md 与工具能力和审批门控。使用独立的 `[all]` 生产环境导出确切依赖版本，用 `pip-audit -r requirements.txt --no-deps --disable-pip` 审计。输入只包含第三方包。
- [ ] 用 `detect-secrets scan --all-files` 扫描 Git 工作树内的发行文件，包含尚未跟踪的新文件，排除 Git 忽略的缓存。逐项核对命中样例与测试数据。
- [ ] 用户验收候选改动。
- [ ] 维护者批准后打标签并发布。

下方记录是历史 wheel 验收，不代表 3.4.0 当前检查状态。2026-11-28 复审记录了当时源码、
wheel/sdist 构建及 twine 检查，具体结果见根目录 A2A_TASK_RUNTIME_DESIGN.md；这些构建不含后续改动。
发布环境的独立安装、多 Python 版本矩阵、依赖审计和发布审批仍需按本清单执行，不能用本地源码验证替代。

## 本地验收记录 · 2026-11-24

以下结果来自 macOS arm64，在源码目录外安装本次构建的 wheel 后运行。测试使用离线模型，MCP 测试启动实际本地服务。

| Python | 全量测试 | 全仓行覆盖率 |
| --- | ---: | ---: |
| 3.11.16 | 1691 通过 | 96.65% |
| 3.12.14 | 1691 通过 | 96.61% |
| 3.13.15 | 1691 通过 | 96.63% |

- Python 3.13 的核心集合 820 项通过，覆盖率 98.32%。三组全量测试均无跳过，各有一条 Starlette TestClient 使用 httpx 的上游弃用提示。
- 三个 Python 版本的基础安装与扩展安装均完成示例 09 的继续执行和取消分支。基础安装另行验证本地知识检索、旧快照恢复和缺少可选依赖时的错误说明。
- 本次解析得到的 36 个第三方生产依赖未报告已知漏洞。密钥扫描检查了 427 个文件，7 个候选经核对均为示例占位符或测试数据。

本轮独立复核覆盖了可能重复写入的并发恢复、租户记忆在子步骤和进程恢复中的归属、相同会话 ID 重用、官方 POR 的真实 HTTP 流以及 MCP 发现时取消。另选 7 个竞态用例，在 Python 3.11 和 3.13 各连续运行 5 轮，70 次执行全部通过。
