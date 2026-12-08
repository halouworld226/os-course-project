# 新增实验说明

基于 `9954dbe` 的可选扩展，实测环境为 Docker + WSL2 Linux。每组重复 3 次，结果已逐字节核验。此目录按实验分开保存说明、复现脚本、图表与结果数据。

| 实验 | 内容 | 主要结论 |
|---|---|---|
| [Aging](aging/README.md) | 对比严格优先级与等待老化，检查普通任务饥饿风险 | 普通首次等待减少 **82.0%**；高优先级平均周转增加 **2.65%** |
| [Cache](cache/README.md) | 对比系统页缓存条件和项目 LRU 容量，包含 **16 / 64 MiB** | 三图重复扫描增至 64 MiB 后完全命中，正常条件耗时减少 **23.2%** |

- Aging 代码位于 `extensions/scheduling/`，实验脚本位于 `issues/aging/`。
- LRU 代码位于 `extensions/cache/`，实验脚本位于 `issues/cache/`。
- 下方各实验的命令均从仓库根目录在 Linux 执行，结果写入新的 `rerun*` 目录。Docker 运行项目测试时使用 `--init`。
- 已有实测记录保留原来的提交号和路径；本次整理未将历史结果伪装成新提交的重新测量。

校验上传的结果文件与统计量：

```bash
python3 issues/verify_results.py
```
