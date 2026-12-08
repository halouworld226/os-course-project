# 并行图像处理与故障恢复系统

新增实验说明与结果：[Aging 与 Cache 实验](issues/README.md)（含 16 / 64 MiB 对照、复现脚本与原始数据）。

文档按主题归档，入口见 [文档导航](docs/README.md)。

## 2026-12-07 演示界面更新

四客户端窗口现在共用主服务与工作进程池，管理员的作业、队列及时间线会同步显示这些作业。
管理员可在顶部直接设置每块附加延时（0/1000/2000 ms），不需要重启；已派发的图块不受更改影响。
“演示优先级插队”会等待普通任务实际运行且仍有积压后再提交高优先级任务；“演示进程恢复”会创建普通任务，随后请手动点击忙 worker 的终止按钮。
这两个演示入口会将延时至少设为 1000 ms，以便观察。性能测试请恢复正常速度。

管理员顶部显示真实 PID、用户、图块及优先级。共用时间线中的高优先级标记表示实际首次派发时间。
点击图像、热力图或时间线里的图块，可联动查看恢复步骤和完整事件历史。
热力图使用离散颜色区分 PID、连续色阶显示毫秒耗时；耗时接近会明确提示。
弹窗被拦截时，底部会提供四个客户端链接，可逐一手动打开；不必修改全局浏览器设置。
四客户端会分别显示未提交、提交中、计算中、已完成等状态。若部分窗口未提交，等待其他已提交任务完成后，点击“放弃未提交客户端并重置”，再启动新一轮；运行中的任务不会被重置，已保存结果不会被删除。启动被拒绝时会关闭本次新开的空白窗口，已有客户端窗口保留。

干净解压后运行：

```bash
python3 build.py --test --tcp
python3 web.py --server build/os_server --data demo-data-v2 --web-port 8766
```

Windows 将 `python3` 改成 `python`，程序路径改成 `build/os_server.exe`；需安装 C++17 g++ 并将其运行库目录加入 PATH。
浏览器手动打开 `http://127.0.0.1:8766`；账号 alice/bob/admin，密码 demo123。
启动网页默认使用同一常驻 C++ 后端的管道模式；课程网络展示仍使用下文双终端 TCP 方式。
本次更新后的新协议必须配套重新编译服务端，不能混用旧版可执行文件。

2026 秋季操作系统实训。C++17 实现服务端、共享四工作进程池、两级优先队列、进程退出恢复和自建 inode 磁盘镜像；Python 标准库提供网页与测试，浏览器展示真实图块、队列、PID 和执行记录。

本分支新增 LRU 缓存、整盘备份恢复、三种调度策略比较和服务器崩溃续算，代码集中在 `extensions/`，默认构建仍为基础版。使用扩展版请看 [扩展说明](extensions/README.md) 和 [Windows 测试指南（简版）](extensions/docs/WINDOWS-TEST-MANUAL.md)。扩展的实测记录为 Windows，Linux 扩展验收仍待完成。

**组员接手顺序：拉取源码 → 跑通 Linux 测试 → 打开网页走一遍演示 → 认领模块和分支 → 提交实际修改／复测记录与英文说明。** `main` 是统一基线，模块分支通过 Pull Request 合并。

## 当前进度：已经做到哪里

| 项目 | 状态 |
|---|---|
| 四个真实常驻 worker，多作业共享进程池 | 已实现、已测试 |
| 普通／高优先级，图块级非抢占，同级 FIFO | 默认严格高优先级；普通图块等待时间不会改变其优先级 |
| 管理员终止、Linux `kill -9`、回收／补进程／重派、唯一提交 | 已实现，真实 Linux TCP 测试通过 |
| 灰度／反色、边缘图块、最终拼图与逐像素校验 | 已实现、已测试 |
| 固定容量 inode 镜像、目录／读写／删除／回收、磁盘满清理、正常重开 | 已实现、已测试 |
| 服务端账号、角色和作业归属检查 | 已实现、已测试 |
| 网页登录、异步上传、真实像素画布、队列、时间线、下载 | 已实现，真实 HTTP 接口测试通过 |
| 浏览器人工演示、截图与现场操作复核 | 组内继续复核，按下方清单留证 |
| 英文报告、英文 PPT、成员贡献、答辩讲解 | 需要四人分别补齐并汇总 |

2026-11-30 已在 Windows 严格构建并从压缩包重新解压复跑；Ubuntu WSL 2 使用 g++ 13.3.0／Python 3.12.3 完成 `python3 build.py --test --tcp`，包括真实 TCP/HTTP、多用户、外部 kill、像素与重启验证。最后一次复查修正了两处轻微前端预览队列清理，并通过 JS 检查。详细证据与验证边界见 [CHECKPOINT.md](docs/releases/CHECKPOINT.md) 和 [evidence/linux-summary.md](evidence/linux-summary.md)。

每位组员的工作是理解负责模块、独立复现测试、完成必要修正、整理英文说明与答辩材料。选做扩展另行决定，当前基础要求不依赖 LRU、整盘备份或服务器崩溃后续算。

## 1. 环境和第一次运行

课程验收统一使用 **Linux／Ubuntu WSL 2**。要求 Python 3.9+、支持 C++17 的 g++ 和 Git；程序无 pip 依赖，不要求 Make/Ninja。Node.js 可选，仅用于额外 JS 模块检查。

Ubuntu 缺少环境时安装：

```bash
sudo apt update
sudo apt install -y build-essential python3 git
```

在 Ubuntu 的持久目录克隆仓库：

```bash
cd ~
git clone https://github.com/halouworld226/os-course-project.git
cd os-course-project
python3 build.py --test --tcp
```

已有克隆目录时，先保存自己的改动，再在 main 执行 `git pull --ff-only`。源码和演示数据应放在持久目录，方便下一次启动和重开结果。

构建测试包含慢作业与真实磁盘满检查，运行数分钟属于正常现象。Linux 会跳过 Windows 专用句柄检查；未装 Node 时明确跳过两个可选 JS 检查。查看最终结果，不要只看编译是否成功。

也可用 GitHub 的 **Code → Download ZIP** 下载当前源码；解压后从项目根目录执行构建。ZIP 不包含 Git 历史，团队开发使用 clone。

## 2. 打开网页：推荐的 Linux TCP 演示

在两个 Ubuntu 终端分别进入同一个仓库目录。

**终端 A：启动 C++ TCP 服务。** 1000 ms 是可关闭的演示延时，让图块和故障过程容易观察。

```bash
cd ~/os-course-project
OS_DEMO_DELAY_MS=1000 ./build/os_server 8080 "$HOME/.local/share/os-course-project/data"
```

**终端 B：启动网页。**

```bash
cd ~/os-course-project
python3 web.py --port 8080 --data "$HOME/.local/share/os-course-project/web" --web-port 8000
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)。WSL 用户在 Windows 浏览器打开该地址。两个终端保持运行；结束演示时先等所有作业完成，再分别 Ctrl+C。下次使用相同数据目录启动，可读取已完成作业。

| 账号 | 密码 | 权限 |
|---|---|---|
| `alice` | `demo123` | 提交、查看、下载自己的作业 |
| `bob` | `demo123` | 同上，用于第二客户端和隔离测试 |
| `admin` | `demo123` | 查看全部作业、真实队列与 PID、终止忙 worker |

演示账号用于本机课程实验。服务监听本机回环；多个客户端可在同一台电脑运行。用不同浏览器配置／隐私会话区分账号，同一浏览器配置中的普通标签页共享登录 Cookie。

数据目录首次自动创建 128 MiB `disk.img`。一个镜像同时由一个 C++ 服务拥有；正常重开使用原目录。v1/v2 普通目录历史无自动导入，首次用本版时选新目录。

### 单终端快速查看界面

开发时也可使用同一个常驻 C++ 后端的管道模式：

```bash
python3 web.py --server ./build/os_server --data "$HOME/.local/share/os-course-project/local-demo"
```

它同样有真实进程、队列和图像结果。课程网络验收运行上面的 TCP 模式和 `--tcp` 测试。Windows 原生开发可用 UCRT MinGW g++，执行 `python build.py --test`，再运行 `python web.py --server build/os_server.exe --data demo-data`；正式演示仍在 Linux 完成。

## 3. 人工测试与截图清单

输入为 **P6 PPM**，最大通道值 255，宽高各 1–2048；支持灰度和反色。每块 64×64，边缘按实际尺寸处理。

| 样例 | 尺寸／图块数 | 用途 |
|---|---|---|
| `samples/normal.ppm` | 512×512，64 块 | 普通任务、观察进度和终止 |
| `samples/high.ppm` | 130×67，6 块 | 高优先级插入、非整除边缘 |
| `samples/edge.ppm` | 65×65，4 块 | 小边缘图块 |

样例可用 `python3 tools/make_samples.py` 重建。按以下顺序验证并截图：

1. **正常处理**：alice 上传 normal.ppm，灰度、普通优先级。观察等待／运行／完成状态、四个 PID 和时间线；完成计数 64/64，下载结果为 .ppm。
2. **高优先级**：先准备好独立登录的 alice、bob、admin 会话。普通任务仍在排队时，bob 提交 high.ppm，反色、高优先级。截图队列和时间线，解释下一个空闲 worker 为什么领取高优先级图块。已运行图块正常完成。
3. **管理员终止**：新建一个较大的普通任务，admin 点击一个当前忙 PID 的终止按钮。记录 worker_exit → tile_requeued → 新 attempt 派发 → tile_committed，最终图像完整且计数不重复。
4. **外部终止**：另一次任务中，从 admin 页面读取当前忙 PID，在第三个 Linux 终端执行 `kill -9 PID`，观察同样的恢复过程。PID 必须取自本次服务的忙进程列表。
5. **权限与重启**：bob 的作业列表不出现 alice 的作业；admin 能查看。任务完成后停服务并用相同目录重开，再登录和下载原结果。

画布：灰色等待、黄色运行、完成块显示真实处理像素，红框表示发生重试。点击图块检查每次尝试的 PID、派发／结束时间和结果。测试性能时把终端 A 的延时设为 0，并记录环境与参数。

更完整步骤见 [DEMO.md](docs/guides/DEMO.md)。网页截图是现场证据；自动 HTTP 通过不等于已经人工确认页面布局。

### 作业取消与安全清理

基础版与扩展版都支持取消已接收的排队中、运行中作业。登录网页后，在作业详情点击 **取消作业**。普通用户可取消自己的作业，管理员可取消任意用户的作业。

演示时开启上文的每块处理延时，提交两张图片，等第一张出现已提交图块后取消它。观察该作业从等待队列消失，详情显示“已取消”；另一张图继续处理并可下载。已经派发的块允许算完，返回值会被丢弃。服务端确认取消前会回收该作业的源图、已保存图块和恢复检查点占用的 inode 与数据块。最后一个图块已提交并进入成品发布阶段时，取消会被拒绝。

TCP 命令行也支持这个流程。第一条命令立即返回作业 ID，将下面的 JOB_ID 替换为该值。

```bash
python client.py --user alice submit samples/normal.ppm --enqueue
python client.py --user alice cancel JOB_ID
python client.py --user alice status JOB_ID
```

网页会保存取消记录；C++ 服务在本次运行中保留最近 16 个失败或已取消作业的诊断信息。重启后已确认取消的作业不会被续算。运行 `python tests/cancellation_check.py build/os_server --tcp` 可复测权限、空间回收、最后一块与取消竞争、重开镜像等行为（Windows 使用对应的 .exe 路径）。

## 4. 四人分工与接力产出

以下为模块认领建议，具体负责人在组内确认，记录真实贡献。

| 角色／分支 | 主要文件 | 接力工作与产出 |
|---|---|---|
| 调度／`feature/scheduler` | `src/job_scheduler.*`、`src/worker.*` | 理解优先级和 IPC；复跑故障、FIFO、唯一提交；整理恢复事件及英文流程说明 |
| 存储／`feature/storage` | `src/inode_fs.*`、`src/storage.*` | 理解磁盘布局与完成标记；复跑磁盘满／回收／重开；制作布局图、数据一致性说明 |
| 网页／`feature/ui` | `web.py`、`static/` | 完成浏览器人工清单和截图；必要的交互修正；准备现场演示脚本 |
| 集成／`feature/integration` | `src/server.cpp`、`src/net.*`、`client.py`、构建与文档 | Linux/TCP/权限总验收；审查 PR 和接口改动；汇总英文报告、PPT、已知限制 |

全组都需要能讲清：一个图块怎样从队列到 worker、worker 退出后怎样重派、为什么只计数一次、结果如何持久化。每人保留实际测试命令／结果和负责章节，报告与 PPT 使用英文。

## 5. 分支与 Pull Request

先接受仓库协作邀请。各自从最新 main 创建模块分支；这些是约定的分支名，由组员首次使用时创建。以调度模块为例：

```bash
git switch main
git pull --ff-only
git switch -c feature/scheduler
```

已有自己的分支时，使用 `git switch feature/scheduler`。工作前运行 `git status`，保存本人的改动，再 `git fetch origin`、`git merge origin/main` 同步基线。

完成一项实际改动并通过对应测试后：

```bash
git status
git add src/job_scheduler.cpp tests/shared_scheduler_check.cpp
git commit -m "Fix priority dispatch after worker recovery"
git push -u origin feature/scheduler
```

上面的 add 文件和提交信息是示例，替换为本次实际改动。随后在 GitHub 创建 PR：**base 为 main，compare 为自己的 feature 分支**。说明问题、最终行为、实际测试和剩余限制；由另一名组员检查后合并。改接口时同时通知相关模块，冲突先和对应负责人核对。

构建产物、镜像、缓存、账号本地会话和演示数据已由 `.gitignore` 排除。提交前检查文件列表；`evidence/` 只放与最终版本对应的真实验收材料。详细操作见 [COLLABORATION.md](docs/guides/COLLABORATION.md)。

## 6. 组员使用 Codex 时的接手提示

在仓库克隆目录打开 Codex，可以按模块使用下面的提示：

```text
请接手本操作系统课程项目的【模块】。先读 README.md、CHECKPOINT.md、REQUIREMENTS.md 和本模块源码，检查 git status 并保留已有未提交改动。在 feature/【模块】分支工作。
现有基础功能已经实现并做过 Linux 验收；先复现负责模块的测试，再根据具体失败或人工测试问题做必要修正。同步修改相关测试和文档，使用真实服务/进程/结果验证。
完成后列出改动、实际运行的测试、未验证事项和报告可用的材料，供队友审查 PR。完整界面截图和成员贡献以实际操作为准。
```

## 7. 文档与测试入口

| 文档／命令 | 用途 |
|---|---|
| [CHECKPOINT.md](docs/releases/CHECKPOINT.md) | 当前实现、实际证据和剩余人工验收 |
| [REQUIREMENTS.md](docs/planning/REQUIREMENTS.md) | 必做要求与验收映射 |
| [DESIGN.md](docs/architecture/DESIGN.md) | 英文架构、数据结构、锁和故障流程 |
| [STORAGE.md](docs/architecture/STORAGE.md) | inode 格式、布局、事务与回收 |
| [PROTOCOL.md](docs/architecture/PROTOCOL.md) | AUTH、ENQUEUE、STATUS、LIST、TILE、KILL 等协议 |
| [WEB.md](docs/architecture/WEB.md)、[DEMO.md](docs/guides/DEMO.md) | 网页与现场演示 |
| `python3 build.py --test --tcp` | 完整 Linux 构建和真实网络验收 |
| `python3 tests/acceptance.py build/os_server --tcp --evidence evidence/my-linux-tcp.json` | 真实进程终止／重派／像素与重启，并导出事件 |
| `python3 tests/http_network_check.py build/os_server` | 真实 HTTP → TCP 后端的多用户流程 |
| `python3 tests/strict_priority_check.py build/os_server` | 四个 worker 下，普通图块等待超过四秒后新来的高优先级图块仍优先派发 |
| `python3 tests/demo_termination_check.py build/os_server` | 演示管理员终止接口、PID 校验、真实进程退出／重派和结果像素；使用真实 C++ 管道服务 |
| `.github/workflows/acceptance.yml` | 推送／PR 的 Linux CI，结果以 Actions 实际记录为准 |

`python3 build.py --test` 运行基础版非网络回归；加 `--tcp` 同时运行四客户端演示及真实 TCP/HTTP 测试。Linux CI 分别运行基础版与扩展版完整套件，新增的扩展 CI 结果以本次提交的 Actions 实际记录为准。

当前边界：固定本机演示账号，16 MiB 帧／文件上限，最多八个在途作业／TCP 请求，每图块最多三次尝试。保证正常重开与逻辑磁盘满清理；服务器异常退出后续算、硬件／掉电恢复、LRU、整盘备份属于尚未承诺的扩展。准确的结果和限制以 checkpoint 为准。
