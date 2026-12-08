# Aging 调度实验

## 实验内容

严格优先级总是先服务高优先级队列，普通任务可能长期等待。新增 `aging`：普通队首等待达到 **1000 ms** 后获得派发机会；两队列都有积压时，下一次再服务高优先级。保持同级 FIFO、非抢占，重试重新计时。

实验固定 4 workers、每图块人工延迟 60 ms，关闭缓存和恢复。积压场景每 500 ms 到达一个高优先级任务，共 6 个；普通任务在 250 ms 到达。另设轻载对照。共 12 次真实 TCP 服务运行、60 张结果图，全部匹配参考结果。

## 实测结果

Linux，3 次均值；人工延迟用于稳定展示排队，不代表原生计算性能。

| 指标 | 条件 | 严格优先级 | Aging | 变化 |
|---|---|---:|---:|---|
| 普通任务首次等待 | 高优先级积压 | 5699.25 ms | 1025.68 ms | **减少 82.0%** |
| 高优先级平均周转 | 同上 | 2246.72 ms | 2306.18 ms | 增加 **2.65%** |
| 普通任务首次等待 | 轻载 | 7.45 ms | 7.25 ms | 无明确改善 |

普通任务准入后 2 秒内，严格优先级三轮均派发 0 个普通图块，Aging 均派发 4 个。图中误差线为样本标准差。

![Aging 对照](figures/aging.png)

**结论：** Aging 在持续积压下改善公平性，但会增加部分高优先级任务时延。1000 ms 是老化阈值，不是完成期限；有限实验展示饥饿风险，不能声称实际观察到无限饥饿。

## 复现

需要 Python 3 和 C++17 g++。从仓库根目录执行：

```bash
python3 extensions/tools/build.py --output build-extensions/issues --test
python3 issues/aging/aging_benchmark.py build-extensions/issues/os_server --output issues/aging/rerun --repeats 3
```

通过标准：输出 `raw.json` 的 `result` 为 `passed`，12 轮的 `pixels_verified` 均为 `true`。重复执行时换一个新输出目录。

数据：[逐轮统计](results/runs.csv)、[汇总](results/summary.json)、[完整事件记录（gzip）](results/raw.json.gz)。gzip 解压后为原始 JSON，未删除事件或队列采样；[来源信息](results/provenance.json)保留源码与程序指纹。
