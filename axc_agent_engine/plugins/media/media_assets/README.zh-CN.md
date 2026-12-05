# 工作区媒体素材库

显式装配 `assets_plugin(SQLiteAssetStore(数据库, 工作区, quota_bytes=...))`，需要 media.processing.v1，提供 media.assets.v1。宿主保留数据库所有权，在 host 关闭后关闭数据库。可选 MediaAssetsPlugin 增加工具；YAML 仅接受 enabled，另需显式授予 media_assets_read/write 能力。

导入复制工作区文件，记录 SHA-256、媒体流、字节数、来源、许可与标签。读取及检索返回保留元数据；更新校验预期版本，仅允许名称、标签、许可或归档状态。原文件保持不变，归档文件仍计入容量。pin(owner, asset_ids) 保护历史引用；仅宿主可释放引用并清除已归档且无引用的库内文件。不内置网络下载器、凭据库或用户账号数据库。

宿主公开导出：ASSETS、AssetImport、AssetLibraryPort、AssetRecord、MediaAssetsPlugin、SQLiteAssetStore、assets_plugin。资源缺失、媒体无效、版本过期、容量不足及数据库失败均直接报错。每个库由一个写入宿主持有；不同应用使用独立数据库和工作区。关闭运行时会停止导入，不关闭宿主资源。

导入只复制工作区文件，外部上传/下载归宿主。引用保护为显式 pin，不自动推断其他项目数据库；允许清理前须保护所有保留历史版本。purge 仅宿主可用，先归档、明确释放引用，再清除。清除中断留下的 `.purge-*` 文件由宿主核对，不自动删除孤儿文件。见[素材库验收](../../../../tests/video_workstation/test_library_and_edits.py)。

注册元数据和接口依赖由 [manifest.json](manifest.json) 定义。

本地导入按 1 MiB 分块复制，并在块间让出执行。取消或宿主关闭会停止复制、移除未完成的自有文件，且不写入素材记录；原文件保留。不留下取消后继续运行的复制线程。
