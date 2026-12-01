# Windows 测试指南（简版）

按顺序执行即可。项目目录：`D:\VScode\OS`；网页：**http://127.0.0.1:8012**。

## 1. 准备

打开三个 PowerShell 终端：**A 运行后端，B 运行网页，C 执行测试命令**。三个终端都先执行：

```powershell
cd D:\VScode\OS
$env:PATH = 'D:\Dev\Dev-Cpp\TDM-GCC-64\bin;' + $env:PATH
```

C 执行：

```powershell
New-Item -ItemType Directory -Force manual-test-output, manual-backups | Out-Null
Test-Path .\build-extensions\os_server.exe
```

返回 `False` 才需要运行 `python extensions/tools/build.py`。本指南使用独立的 `demo-data-manual` 和 `web-data-manual` 目录，重启保留数据。

## 2. 启动

**A：**

```powershell
$env:OS_SCHED_POLICY = 'priority'
$env:OS_CACHE_BLOCKS = '256'
$env:OS_RECOVERY = '1'
$env:OS_DEMO_DELAY_MS = '1000'
.\build-extensions\os_server.exe 8092 demo-data-manual
```

看到 `PORT 8092` 后，**B 执行：**

```powershell
python web.py --extensions --port 8092 --data web-data-manual --web-port 8012
```

打开网页。账号可选 **alice、bob、admin**，密码均为 **demo123**。

**后文“停服”统一指：等任务完成，先在 B 按 Ctrl+C，再在 A 按 Ctrl+C。重启先 A、后 B；B 重启后重新登录。**

## 3. 网页基础测试

### 3.1 图片处理

alice 登录 → 左侧“提交作业” → 选择文件、操作 → 点击“开始处理”。不勾选故障演示。

| 文件（均在 samples 目录） | 操作 | 完成计数 |
|---|---|---|
| edge.ppm | 灰度化 | 4/4 |
| high.ppm | 反色 | 6/6 |
| normal.ppm | 灰度化 | 64/64 |

**通过：** 三个任务完成，网页有结果图，“下载结果”可用。PPM 用网页预览即可，Windows 看图软件可能打不开。

### 3.2 用户隔离

1. 记下 alice 的一个作业 ID；点击右上角“退出”，换 bob 登录。
2. bob 的列表不应出现该 ID。用 bob 上传一张图，记下新 ID。
3. 退出，换 admin 登录：应能看到两人的 ID。
4. 换回 alice：不能看到 bob 的那个 ID。

**通过：** 普通账号只看自己的作业，admin 看全部。

### 3.3 终止一个 worker

1. 用 **Edge 登录 alice、Chrome 登录 admin**，同时打开网页。
2. alice 提交 `samples\normal.ppm`，不勾选故障演示。
3. 立即切到 admin 的“就绪队列与工作进程”。找到该作业的忙 PID，记下图块编号，点击旁边的“终止 PID …”**一次**。
4. 左侧选择该作业，在“图块尝试历史”中筛选刚才的图块。

**通过：** 出现“进程退出 → 重新入队 → 新尝试派发 → 已提交”，最终仍为 **64/64**。

没有按钮通常是任务已结束或账号不是 admin；PID 已不忙就换一个。此处不关闭终端 A。

## 4. LRU 缓存

目的：验证重复读取可以复用内存中的数据。先完成 `edge.ppm`，等待所有任务结束，并关闭项目网页标签，避免轮询干扰。

### 4.1 C 登录管理员

```powershell
$manualBase = 'http://127.0.0.1:8012'
Invoke-RestMethod "$manualBase/api/login" -Method Post -ContentType 'application/json' -Body '{"username":"admin","password":"demo123"}' -SessionVariable manualAdmin | Out-Null
```

### 4.2 C 连续下载两次

整段复制执行：

```powershell
$manualJobs = (Invoke-RestMethod "$manualBase/api/jobs" -WebSession $manualAdmin).jobs
$manualSmall = $manualJobs | Where-Object {
    $_.state -eq 'complete' -and $_.status.width -eq 65 -and $_.status.height -eq 65
} | Select-Object -Last 1
if ($null -eq $manualSmall) { throw '请先完成 samples/edge.ppm' }
$manualUrl = "$manualBase/api/jobs/$($manualSmall.ticket)/download"
foreach ($manualIndex in 1, 2) {
    Invoke-WebRequest -UseBasicParsing $manualUrl -WebSession $manualAdmin -OutFile "manual-test-output/cache-$manualIndex.ppm"
    Write-Output "第 $manualIndex 次下载后的统计："
    (Invoke-RestMethod "$manualBase/api/extensions" -WebSession $manualAdmin).cache | Format-List
}
Get-FileHash manual-test-output/cache-1.ppm, manual-test-output/cache-2.ppm
```

**通过：** 两个哈希相同；第二次 `hits` 增加，`disk_reads` 不增加。

### 4.3 关闭缓存，做对照

目的：证明上一步的命中来自缓存。**不用重新上传图片。**

1. 停服。在 A 执行：

```powershell
$env:OS_CACHE_BLOCKS = '0'
.\build-extensions\os_server.exe 8092 demo-data-manual
```

2. B 用第 2 节命令重启；C 重做 **4.1、4.2**。
3. **通过：** `capacity=0`、`hits=0`，第二次 `disk_reads` 增加；两个文件哈希仍相同。
4. 测完停服，在 A 把 `OS_CACHE_BLOCKS` 改回 `256`，再启动 A、B。

`hits` 是缓存命中次数；`disk_reads` 是程序读数据块的次数，不是物理硬盘 IO 次数。

## 5. 调度策略比较

**网页观察：** 用 priority 策略，alice 先提交普通 `normal.ppm`，随后 bob 提交高优先级 `high.ppm`。admin 应看到空闲 worker 优先接高优先级图块，已运行的普通图块不中断。

**自动比较：** 停止人工提交，让机器尽量空闲，在 C 执行：

```powershell
$manualCompare = 'manual-test-output/policies-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
python extensions/tools/compare_policies.py build-extensions/os_server.exe --output $manualCompare --repeats 3
Import-Csv (Join-Path $manualCompare 'summary.csv') | Format-Table
```

**通过：** 输出 `PASS 9 real TCP runs`，核对 54 张结果图；目录生成 `summary.csv`、`runs.csv`、`jobs.csv` 和 `raw.json`。

三种策略：priority 高优先级先取；fifo 按入队顺序；round_robin 在作业间轮转。工具会自动切换策略，性能测试默认无人工延时。

## 6. 整盘备份恢复

1. 下载一个已完成作业的结果，保存为 `manual-test-output/old-before.ppm`，记下作业 ID，然后**停服**。
2. C 执行备份和校验，保留这个终端及变量：

```powershell
$manualBackup = 'manual-backups/snapshot-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
python extensions/backup/backup.py backup --image demo-data-manual/disk.img --output $manualBackup
python extensions/backup/backup.py verify --backup $manualBackup
```

3. 看到 `verified: true` 后，重启 A、B，再提交一个新作业，等它完成后停服。
4. C 恢复旧备份：

```powershell
python extensions/backup/backup.py restore --backup $manualBackup --image demo-data-manual/disk.img
```

5. 重启 A、B，下载旧作业结果为 `manual-test-output/old-after.ppm`。C 比较：

```powershell
Get-FileHash manual-test-output/old-before.ppm, manual-test-output/old-after.ppm
```

**通过：** 两个哈希相同；恢复输出的 `preserved_image` 指向原镜像保留副本；备份后新建的作业显示 `unavailable`。

备份/恢复必须停服，每次备份使用新目录。不要删除锁文件绕过保护。

## 7. 整个服务器崩溃后续算

1. alice 提交 `samples\normal.ppm`，记下 ID；计数大于 0、小于 64 时，在 C 执行下面整段。它只终止本指南的 8092 后端：

```powershell
$manualPids = @(Get-NetTCPConnection -LocalPort 8092 -State Listen |
    Select-Object -ExpandProperty OwningProcess -Unique)
if ($manualPids.Count -ne 1) { throw '未找到唯一测试服务' }
$manualProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($manualPids[0])"
$manualExe = (Resolve-Path .\build-extensions\os_server.exe).Path
if ($manualProcess.ExecutablePath -ne $manualExe -or
    $manualProcess.CommandLine -notmatch 'demo-data-manual') {
    throw '不是本指南的测试服务，已停止操作'
}
Stop-Process -Id $manualPids[0] -Force
```

2. **B 保持运行**，在 A 重启同一个后端：

```powershell
.\build-extensions\os_server.exe 8092 demo-data-manual
```

3. 刷新网页，查看原作业，**不要重新上传**。

**通过：** 原 ID 和归属不变，已保存图块保留，剩余图块继续处理，最终 64/64、能下载。

任务太快时，停服后在 A 设置 `$env:OS_DEMO_DELAY_MS = '2000'`，重启 A、B 再试。一次终止即可；每图块最多三次尝试。这验证进程崩溃，不验证电脑断电。

## 8. 自动验收（可选）

C 执行完整套件，使用独立编译目录避免覆盖正在运行的 exe：

```powershell
python extensions/tools/build.py --output build-extensions/manual-check --test *> manual-test-output/full-suite.log
$manualExit = $LASTEXITCODE
Get-Content manual-test-output/full-suite.log -Tail 25
Write-Output "ExitCode=$manualExit"
```

**通过：** 等待数分钟后 `ExitCode=0`，末尾为 `Extension build and requested checks completed.`。符号链接权限导致的 skip 应记为跳过。

## 9. 快速排查与记录

| 问题 | 处理 |
|---|---|
| 网页打不开 | 检查 A、B 都在运行，访问端口是 8012 |
| 端口被占用 | 检查是否重复启动 |
| 缺少 DLL | 在对应终端执行第 1 节 PATH 命令 |
| 401 / 403 | 重新登录 / 换 admin |
| LRU 重复读仍增加 disk_reads | 等任务完成、关闭项目网页，使用 edge.ppm，确认缓存非 0 |

每项记录“通过/失败 + 截图或日志”：□ 图片处理　□ 用户隔离　□ worker 重派　□ LRU 对照　□ 调度比较　□ 备份恢复　□ 崩溃续算。

更多参数见 [扩展说明](../README.md)；历史验收见 [WINDOWS-RESULTS.md](WINDOWS-RESULTS.md)。
