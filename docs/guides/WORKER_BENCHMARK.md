# 工作进程数量实验

双击项目根目录的 `benchmark.cmd`，输入最大 worker 数（4～50），点击“开始实验”。程序独立于网页运行，调用同一份 C++ TCP 服务和同一套图块、进程通信、调度及 inode 存储代码。命令行运行：

```powershell
.venv\Scripts\python.exe tools\worker_benchmark.py --max-workers 16
```

启动器会先将服务编译到 `build/benchmark/os_server.exe`。命令行使用前也要先编译该文件。实验在 `build/worker-benchmarks/时间戳/` 保存 80 张 P6 PPM 原图、数据清单、每次运行的 `runs.csv`、每档三次运行中位数的 `results.csv` 和服务日志。实验程序启动临时 C++ 服务，设置 `OS_WORKERS`、`OS_MAX_JOBS=80`、`OS_DISK_MIB=512` 和 `OS_DEMO_DELAY_MS=0`；每次运行使用独立磁盘镜像，结束后清理。

80 张原图按对数间隔分布于约 10 KiB～2 MiB，内容各不相同。四个短连接发送者把 80 个作业提交到同一服务端队列；其余作业在真实 worker 池中排队。每张图完成后，程序核对结果字节与独立反色计算结果，并核对已完成图块数。

## 指标口径

| 指标 | 计算方式 | 用途 |
| --- | --- | --- |
| `elapsed_s` | 第一张开始提交至全部作业完成；三次中位数 | 峰值批次总时间，越低越好 |
| `images_per_s` | 80 / 批次总时间 | 图像吞吐量，越高越好 |
| `input_mib_per_s` | 80 张输入字节总量 / 批次总时间 | 排除图片大小差异后的数据吞吐量 |
| `latency_p50_s`、`latency_p95_s`、`latency_p99_s` | 各作业开始提交至轮询发现完成的时间分位数 | 典型和尾部等待时间，越低越好 |
| `enqueue_p95_s` | 开始提交至服务返回作业号的 P95 | 区分请求接收与后台处理 |
| `busy_workers_mean`、`worker_occupancy` | 每 100 毫秒从 `QUEUES` 采样忙 worker 数及其占比 | 判断 worker 是否长期闲置 |
| `queue_depth_peak` | 采样到的最大待处理图块数 | 判断峰值排队压力 |
| `relative_speedup` | 4 worker 批次时间 / 当前批次时间 | 与课程最低配置相比的加速比 |
| `relative_efficiency` | 相对加速比 × 4 / worker 数 | 增加进程的边际收益 |
| `verified`、`total_tiles` | 校验通过的图像数、全部图块数 | 确认性能结果对应完整正确的处理 |

曲线展示批次总时间、图像吞吐量、P95 完成时间和相对并行效率。连续两次增加 worker 后，吞吐量每次提升都低于 5%，且 P95 未比前两档起点恶化超过 10%，程序标出一个**初步收敛点**。该点用于缩小复测范围；正式结论应结合原始三次数据、队列和 worker 忙碌率判断。

忙碌率表示 worker 正在负责图块，包含进程间传输和等待提交的时间，不能当作 CPU 使用率。吞吐量停止增长且队列仍长时，可进一步用系统性能分析工具检查 CPU、磁盘和锁竞争，再决定优化方向。

指标选择参考了 [Google SRE 的延迟、流量、错误、饱和度四类信号](https://sre.google/sre-book/monitoring-distributed-systems/)、[JMeter 对吞吐量和响应时间的定义](https://jmeter.apache.org/usermanual/glossary)及其[分位数报表](https://jmeter.apache.org/usermanual/generating-dashboard.html)，以及 [Intel 对并行程序串行部分与加速上限的说明](https://www.intel.com/content/www/us/en/docs/advisor/user-guide/2025-0/use-amdahl-law.html)。
