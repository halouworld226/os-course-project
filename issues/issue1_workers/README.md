# Issue 1：worker 数量实验

这里归档 11 组运行记录、415 次实际测量；所有测量的图片结果均通过校验。项目使用的图像格式为 P6 PPM。

先读[实验记录与结论](实验记录与结论.md)，再看[平台实现与完整参数](平台实现与参数.md)。两份文档分别回答“选多少”与“数据怎样产生”。

| 位置 | 内容 |
| --- | --- |
| `platform/` | 实验窗口、Linux 资源限额、理论模型、随机顺序复测、绘图与图片清单生成代码。双击 `platform/start-experiment.cmd` 打开实验窗口。 |
| `data/images.csv` | 80 张 P6 PPM 图片逐张的尺寸、字节数、图块数、优先级和 SHA-256。 |
| `data/runs/` | 各次实验的原始 CSV、参数 JSON 和曲线。目录名与实验记录表中的编号一致。 |
| [答辩对比图](data/runs/20261207-231917/choice.png) | 随机顺序复测的平均完成时间、P95 和吞吐量。 |

实验窗口在 Windows 显示，真实 C++ 服务和资源限额在 `D:\GZIC_Study\Ubuntu` 的 Ubuntu 环境中运行。新实验默认导出到 `D:\GZIC_Study\Ubuntu\benchmark-results`；`data/runs/` 保存本次分析所用记录。仓库根目录的 `client.py`、`build.py` 和 `src/` 是实验所调用的服务代码；`platform/` 保存了本议题使用的实验脚本快照。
