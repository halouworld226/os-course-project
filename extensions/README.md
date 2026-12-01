# 附加功能（A 方案）

需要亲自测试时，请从 [Windows 使用与测试手册](docs/WINDOWS-TEST-MANUAL.md) 开始：包含独立测试环境、四项扩展的操作步骤、通过标准和测试记录表。

扩展代码集中在本目录。`src/` 仅增加块缓存入口、队列选择、恢复种子和启动扫描接入。
`OS_EXTENSIONS` 编译开关控制 C++ 扩展；原 `python build.py --test --tcp` 仍构建基础版。
本次以 Windows 为实际验收环境，Linux 分支保留但未在本轮执行。

## 构建和运行

在项目根目录执行，Python 3.9+、C++17 g++，无需 pip 依赖：

```powershell
python extensions/tools/build.py --test
python extensions/tools/run.py
```

构建到 `build-extensions/`，网页默认 `http://127.0.0.1:8001`，数据默认
`demo-data-extensions/`，不会覆盖原演示目录。账号 alice/bob/admin，密码 demo123。
三个策略都可使用原网页；附加管理和比较入口为下方命令行工具。
关闭时先等待作业完成，再 Ctrl+C。重开同一目录会自动续算已接收的未完成作业。

```powershell
python extensions/tools/run.py --policy round_robin --cache-blocks 512 --delay-ms 300
```

Windows 工具会优先使用 PATH 中的 g++，找不到时尝试本机已安装的 TDM-GCC。
其他机器可用 `--compiler C:\path\to\g++.exe` 指定构建工具；运行时仍需将相应编译器
的运行库目录加入 PATH。本机路径只在工具层使用，C++ 模块不依赖该路径。

若使用 CMake，可在独立目录配置 `-DOS_ENABLE_EXTENSIONS=ON`；默认 OFF。
直接构建脚本是本次实际验证的构建入口。

## 模块和配置

| 目录 | 责任 | 配置 |
|---|---|---|
| cache/ | 4096 字节数据块 LRU，写前失效；元数据不缓存 | `OS_CACHE_BLOCKS=256`，0 关闭，最大 65536 |
| backup/ | 停服整盘备份、SHA-256 验证、保留原盘的恢复 | 独立 Python CLI |
| scheduling/ | 双优先级 FIFO、全局 FIFO、按作业轮转 | `OS_SCHED_POLICY=priority/fifo/round_robin` |
| recovery/ | 接收记录、持久化尝试历史、启动续算 | `OS_RECOVERY=1`，0 关闭 |
| integration/ | 网页 ticket 与镜像状态同步、扩展管理接口 | `web.py --extensions` |
| tools/ | 扩展构建、网页启动和真实调度比较 | 不替换根目录工具 |
| tests/ | 各模块测试、进程强制终止和联合验证 | 临时独立镜像 |

配置在启动时生效。`run.py` 的参数覆盖对应环境变量。性能测试使用 `--delay-ms 0`。
基础版忽略上述扩展设置。不要同时让两个进程打开同一镜像。

TCP 模式也可直接启动：

```powershell
$env:PATH = 'D:\Dev\Dev-Cpp\TDM-GCC-64\bin;' + $env:PATH
$env:OS_SCHED_POLICY = 'priority'
$env:OS_RECOVERY = '1'
.\build-extensions\os_server.exe 8081 demo-data-extensions-tcp
# 在另一个终端：
python web.py --extensions --port 8081 --data web-data-extensions --web-port 8001
```

管理员协议 `AUTH admin demo123\nEXTENSIONS` 返回实际策略、恢复开关和缓存统计。
缓存统计中的 disk_reads 是程序发起的数据块读取次数，不等于物理磁盘 IO。
普通用户无权访问该管理命令。
网页的管理员接口 `/api/extensions` 同样提供这些统计。扩展启动器会启用独立的
网页恢复适配器：刷新原 ticket 的真实状态，恢复旧镜像后将不再存在的记录标为
unavailable，而不会继续显示为已完成。

## 整盘备份和恢复

先停止使用该镜像的服务；工具会检查同一个镜像锁，使用中直接拒绝：

```powershell
New-Item -ItemType Directory -Force backups
python extensions/backup/backup.py backup --image demo-data-extensions/disk.img --output backups/snapshot-01
python extensions/backup/backup.py verify --backup backups/snapshot-01
python extensions/backup/backup.py restore --backup backups/snapshot-01 --image demo-data-extensions/disk.img
```

备份目录必须是新目录。恢复目标父目录必须存在。恢复成功时会返回保存原镜像的
`.pre-restore-...` 路径。工具先检查清单、完整 SHA-256、格式、几何及有效元数据银行，
再复制到临时文件并验证，最后替换。无效备份不会覆盖目标。
备份涵盖输入、所有者、图块、结果以及续算状态；已中断任务的备份恢复后也可续算。
它不是在线快照或整盘修复工具。命令输出是 JSON，详细说明见 backup/README.md。

## 续算语义

原始图片、账号和任务描述已保存后，才写入 `ready.txt` 接收标记。
每次派发前，将尝试编号和事件写入 `checkpoint.txt`；图块沿用独立 `.rgb` 文件。
启动时按照持久化接收序号恢复任务：载入已保存图块，只派发缺失图块，保留原 ID、
所有者、高/普通优先级及尝试编号。每块总尝试上限为三次，包含中断的派发。

当图块已写好、对应提交事件尚未持久化时，恢复扫描补入一条 `recovered:true`
的提交事件，其时间表示恢复确认时间。全图已写但完成标记缺失时重新完成最终发布。
缺失/无效检查点明确拒绝启动，保留镜像供检查。没有接收标记的旧版或半创建任务不
会被猜测参数后自动执行，也不会自动删除。正常已完成任务保持不变。

本功能应对服务进程被强制终止后的重启，不承诺掉电、磁盘硬件故障或任意镜像损坏。
断线时客户端不能确定提交是否已收到，仍应查询原任务，不自动重放有副作用的提交。
当前网页管道后端被终止后需重开 `run.py`，没有后台守护进程自动拉起服务。

## 调度策略比较

```powershell
python extensions/tools/compare_policies.py build-extensions/os_server.exe --output build-extensions/comparison --repeats 3
```

若需观察调度过程，另外指定 `--delay-ms 30` 并使用新输出目录。
比较使用六个独立定时 TCP 客户端、相同图片/目标到达时刻/四工作进程，校验全部输出像素，
记录实际发送偏差，轮换策略测量顺序。默认关闭块缓存以隔离策略，保持恢复功能开启。
输出 raw.json、jobs.csv、runs.csv、summary.csv；零延时性能和带延时演示分别标记。
小规模 Windows 结果用于解释取舍，不代表普遍性能排名。

## 验证入口

`python extensions/tools/build.py --test` 运行独立扩展测试和实际服务回归。
原版完整回归仍通过根目录 `build.py` 执行；不要覆盖正在运行的可执行文件，
可加 `--output .local-deployment/build-regression`。
备份测试中的 Windows 符号链接用例在系统不允许创建链接时明确跳过，不计作通过。
本轮实测结果与日志索引见 docs/WINDOWS-RESULTS.md。
