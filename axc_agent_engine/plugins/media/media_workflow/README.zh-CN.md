# 可复用媒体配方

宿主显式装配 `workflows_plugin(SQLiteRecipeStore(Path(...)))`，同时提供 media.generation.v1、media.processing.v1、media.transforms.v1；本插件提供 media.workflows.v1。宿主在 host 关闭后关闭数据库。MediaWorkflowPlugin 可选增加工具；YAML 仅接受 enabled，并需显式授予 media_workflow_read/write 能力。

用乐观版本校验保存不可变配方。可替换输入写为 `{"$input": "slot"}`；前序结果写为 `{"$step": "step-id", "output": 0}`。保存时检查引用与环。支持 generate、render、thumbnail、extract_audio、image、preview、contact_sheet、captions；参数沿用媒体 DTO，不存可执行代码或资源对象。start 固定已保存版本与精确输入，advance 只有限推进一步，重启后保留已完成结果和哈希。

生成步骤停在 awaiting_authorization。宿主读取 pending_request，通过现有 GenerationService 报价并批准，再 bind_job 绑定精确匹配的授权作业。Agent 工具不能授权或替换作业编号，未知提交只查询原作业。生成作业未完成时，输入哈希在两次推进及重启之间保持固定。本地操作中断后停在 running，须宿主 reconcile(实际输出路径) 或确认输入哈希（包括每条字幕的独立字体）未变后 retry；禁止覆盖已有输出。已完成结果内容改变会报错。取消保留产物，停止在途操作并核对生成作业。配置、资源、工具异常直接传播，不吞成质量反馈。

succeeded 只表示配方执行完毕，不代表任务验收。推理和独立验收继续使用 POR/ReAct/EO 与媒体/制作审查；本插件是确定性媒体流程，不是另一套推理循环或调度器。关闭时等待自己的在途请求并释放服务借用；存储、供应商和处理器仍归宿主。每个数据库采用单写入宿主。

公开导出：WORKFLOWS、MediaRecipe、MediaWorkflowPort、RecipeRevision、RecipeRun、RecipeStep、StepReceipt、MediaWorkflowPlugin、SQLiteRecipeStore、workflows_plugin。

宿主方法为 `save_recipe(recipe, expected_revision)` / `read_recipe(id, revision)`。配方和版本 DTO 可序列化 JSON，用于导入导出及复用模板；每次运行绑定新的输出路径。captions 使用 CaptionFileRequest，可把规范化转写结果变为 SRT/VTT/JSON。见[恢复/取消验收](../../../../tests/video_workstation/test_recipes.py)及[字幕文件验收](../../../../tests/video_workstation/test_export_and_regressions.py)。配方推进器不执行模型推理。

注册元数据和接口依赖由 [manifest.json](manifest.json) 定义。
