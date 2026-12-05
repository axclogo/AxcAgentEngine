# 应用交付

`release_plugin(root, publisher, allow_publish=False)` 提供 `RELEASES`。prepare 按显式构建清单复制到新交付目录，保存哈希及源码标识；read 读取记录。publish 需要宿主允许且记录尚未发布，先写持久意图再调用宿主持有的 Publisher。pending/unknown 只用原请求 ID reconcile/cancel，不自动重提；提交中崩溃在重启后变为 unknown。发布器必须允许原响应丢失时仍按请求 ID 查询。DirectoryPublisher(root) 为真实的本地目录原子发布，返回 file:// 地址，不是公网托管。外部托管适配、凭据和网络归宿主。关闭时取消在途调用并保留未知副作用，不关闭外部发布器。资源异常直接抛出，不作为质量反馈吞掉。

包标识、注册入口与接口依赖以 [manifest.json](manifest.json). 不修改默认组合或 Agent YAML。宿主公开导出见 [host.py](host.py).

完整装配与可执行示例： [Game Studio](../../../game/game_studio/README.zh-CN.md). 回归及公开宿主验收： `tests/game_studio/`.

`list_releases` 供代码与 UI 调用方发现记录；游标分页按 ID 排序。

DirectoryPublisher 只复制清单中的文件，在原子发布前验证暂存内容哈希。非法发布 ID 在写文件前报错；准备目录中额外出现的文件不会交付。

准备交付时，文件与记录先写入同一暂存目录，再整体移入正式目录；记录写入失败不会留下无记录的交付目录。
