# Cache 缓存实验

## 实验内容

项目 LRU 使用 4096 字节块。实验包含单图重复读取、独立预览文件，以及三张大图按 A→B→C 轮流扫描。每张大图约 12 MiB，三图块负载合计约 **36.05 MiB**。

比较三种 Linux 页缓存条件：不清空、仅开头清一次、每次文件读取前清空。后者保留项目 LRU，用于观察系统页缓存无法跨次保留数据时的作用。清理后用 `mincore` 确认镜像驻留页为 0。

## 实测结果

Linux，每组 3 次中位数。先各读一次建立缓存，再统计下表的重复读取总耗时；不含清缓存和校验耗时。

| 负载 | 系统页缓存条件 | 对照 | 优化后 | 加速比 |
|---|---|---:|---:|---:|
| 单张大图，6 次 | 不清空 | 禁用：37.22 ms | 16 MiB：30.07 ms | **1.24×** |
| 单张大图，6 次 | 开头清一次 | 禁用：37.11 ms | 16 MiB：27.26 ms | **1.36×** |
| 单张大图，6 次 | 每次清空 | 禁用：93.98 ms | 16 MiB：32.47 ms | **2.89×** |
| 三张大图，9 次 | 不清空 | 16 MiB：63.13 ms | 64 MiB：48.46 ms | **1.30×** |
| 三张大图，9 次 | 开头清一次 | 16 MiB：63.92 ms | 64 MiB：42.12 ms | **1.52×** |
| 三张大图，9 次 | 每次清空 | 16 MiB：123.44 ms | 64 MiB：43.28 ms | **2.85×** |

三图的 16 / 64 MiB 数据来自同轮复测；图中误差线为最小—最大范围。

![16 与 64 MiB 对照](figures/capacity64.png)

| 三图重复阶段指标 | 16 MiB | 64 MiB |
|---|---:|---:|
| 项目缓存命中率 | 50% | **100%** |
| 缓存淘汰次数 | 27,684 | **0** |
| 每次清系统缓存时的 Linux 存储读取量 | 109.46 MiB | **0 MiB** |

**结论：** 64 MiB 能保留全部三张图，正常条件较 16 MiB 减少 23.2% 耗时。首次加载仍有成本；容量不足可能频繁淘汰。“每次清空”是人工压力条件，不能直接当作日常收益。Linux 存储读取记账也不等于宿主机 SSD 物理 IO。

## 复现

需要 Linux、Python 3 和 C++17 g++，从仓库根目录执行：

```bash
mkdir -p build-extensions/issues
g++ -std=c++17 -O2 -Wall -Wextra -Wpedantic -Werror -pthread -DOS_EXTENSIONS -DCACHE_PAGE_CONTROL -Isrc src/inode_fs.cpp issues/cache/cache_workload.cpp -o build-extensions/issues/cache_workload

# 不清系统页缓存：无需清缓存权限。
python3 issues/cache/cold_cache_benchmark.py --exe build-extensions/issues/cache_workload --output issues/cache/rerun-normal --scenarios fullscan2048 --capacities 0 4096 16384 --modes normal

# 三种系统页缓存条件：需要能写 /proc/sys/vm/drop_caches。
sudo python3 issues/cache/cold_cache_benchmark.py --exe build-extensions/issues/cache_workload --output issues/cache/rerun-cold --scenarios fullscan2048 --capacities 0 4096 16384
```

清页缓存影响共享该 Linux 内核的应用。Docker 内仅 `sudo` 不够，需要在已获准清共享缓存的环境中使用 `--privileged --user root --init`；Windows/VHD/设备缓存未清空。

三条件复现通过标准：27 个进程、117 次页缓存清理验证成功，所有返回字节正确；64 MiB 重复阶段 miss 与淘汰为 0。重复执行须更换输出目录。

数据：[页缓存实验](results/page-cache/summary.json)、[最新 64 MiB 对照](results/capacity64/summary.json)。对应目录保留 `raw.jsonl`、环境、元数据和历史工具快照。完整五负载测试可省略 `--scenarios`、`--capacities`，默认比较禁用 / 1 / 16 MiB。
