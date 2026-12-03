# Reproducible demonstration

## Linux build and initialize

Requirements: Linux, Python 3.9+, a C++17 g++ compiler, POSIX threads. Node.js is optional for a standalone JavaScript state test. No pip dependencies are required. Ubuntu packages: `sudo apt install build-essential python3`. CMake is optional.

From the extracted project root:

```bash
python3 build.py --test --tcp
python3 tools/make_samples.py
```

Use a new data directory. The C++ server creates its fixed 128 MiB inode disk image automatically. Two C++ servers cannot open the same image concurrently. Do not copy or delete an image while its server is running.

## Recommended network demonstration

Terminal A:

```bash
OS_DEMO_DELAY_MS=500 ./build/os_server 8080 demo-data-release
```

Terminal B:

```bash
python3 web.py --port 8080 --data web-data-release --web-port 8000
```

Open `http://127.0.0.1:8000` in separate browser profiles/private sessions for alice, bob and admin. All passwords are `demo123`. Separate tabs in the same profile share cookies and therefore are not separate signed-in users. The server intentionally listens on loopback; the guide permits multiple clients on one machine.

1. As alice, upload `samples/normal.ppm`, grayscale, normal priority.
2. As bob, upload `samples/high.ppm`, invert, high priority while normal work is still queued.
3. As admin, inspect the actual ready queues and worker PIDs. The next idle worker takes high-priority tiles; already-running tiles are not preempted.
4. Click a busy PID's termination button. Inspect `worker_exit`, `tile_requeued`, the new dispatch with a larger attempt ID, and its single final `tile_committed` event.
5. Repeat with a fresh normal job. Select a currently busy PID from the admin queue view, then in terminal C execute `kill -9 PID` (replace PID with that number). Never kill the server or an unrelated process. Observe the same recovery sequence.
6. Click a tile to inspect its execution records. Grey tiles wait, yellow tiles run, completed tiles show actual processed pixels, and red borders identify retried tiles. The history table records the PID, attempt, event and time. The timeline links dispatch to completion or process exit.
7. Download completed images. Use the automatic acceptance commands below for independent serial pixel comparison.
8. Wait for every job to complete, stop both processes with Ctrl+C, then restart them using the same data directories. Sign in again and download completed results. The C++ `LIST` command discovers committed jobs from the image even with a fresh web data directory.

The optional delay is only for observing scheduling/failure. Disable it for performance measurements and record the CPU, OS, compiler, image dimensions, worker count and parameters. Windows PowerShell sets it using `$env:OS_DEMO_DELAY_MS='500'` and clears it using `Remove-Item Env:OS_DEMO_DELAY_MS`. Use `python` and `build/os_server.exe` there.

## Automated acceptance and real event evidence

```bash
python3 tests/acceptance.py build/os_server --tcp --evidence evidence/linux-tcp.json
python3 tests/http_network_check.py build/os_server
```

The first command starts a fresh real TCP server, concurrently submits alice/bob jobs, observes four distinct busy PIDs, performs administrator and external OS termination, verifies retry order and unique commits, checks every final pixel against an independent serial reference, rejects cross-user download, restarts the server and exports committed results. Evidence is written only after every assertion passes. It contains real job IDs, PIDs, timestamps and attempt events.

The second command uses real HTTP clients, cookies and the web handler, backed by real TCP C++. It covers two user uploads, a third high-priority arrival, administrator termination, tile preview, download, permissions and history discovery with a fresh web directory. It does not replace manual browser layout inspection.

`python3 tests/acceptance.py build/os_server` exercises the same service over pipes and is useful when local network policy blocks sockets. A pipe pass is not a TCP pass. `tests/http_check.py` checks the real HTTP parser using an in-memory connection and a real C++ process; it also does not establish network connectivity.

## Limits

Inputs are binary P6 PPM, maximum channel 255, dimensions 1–2048. Implemented operations are grayscale and invert. A frame/file is limited to 16 MiB; at most eight backend jobs and eight concurrent TCP requests are admitted. Each worker handles one tile and each tile receives at most three attempts. Completed jobs are immutable.

Demo accounts use fixed local passwords. This is a local course demonstration, not a public Internet service. Server-crash resumption, device/power-loss durability, LRU and full-image backup/restore are optional extensions, not implemented claims. Normal completed-job persistence is implemented and tested.
# 管理员四进程演示

登录 admin 后，在主页的“四进程故障恢复演示”区域分别选择四张不同的 P6 PPM 图片，再选择处理方式并点击“启动四个客户端与并行处理”。未选图片时依次使用 `samples/normal.ppm`、`normal-2.ppm`、`normal-3.ppm`、`normal-4.ppm`，四张均为 512×512 的不同图像。主页打开四个只读观察窗口，每个窗口对应一个独立 TCP 客户端、一个作业和一张图片。演示账号依次为 alice、bob、admin、alice；第四个客户端是 alice 的独立连接。再次演示时复用这四个窗口。首次使用时允许本站弹出窗口。

演示启动独立的 C++ TCP 服务和共享的四个真实工作进程，数据保存在网页数据目录下的 `process-demos/`。四个客户端同时提交四个作业，调度器按队列把图块分给空闲进程，工作进程会在不同作业之间流动。演示进程每块延时 350 毫秒；一个作业处理到约一半时，调度器自动终止一个真实工作进程，随后补进程并重新派发图块。每次演示自动中断一次，四张图片合计至少包含 32 个图块。四个窗口分别显示本作业的图块、实际处理 PID、逐像素比较和 PPM 下载。自动中断由演示服务的 `OS_DEMO_AUTO_HALF=1` 开启，普通服务保持原有行为。

该演示按课程指引 2.2、2.4、2.5 节展示四个工作进程、故障恢复和真实状态。Linux 验收时使用 Linux 编译的服务程序；网页启动参数 `--server` 指向演示所用的本地 C++ 可执行文件。原有 TCP 多客户端演示继续使用下文流程。

自动检查：`python tests/demo_check.py build/os_server.exe`，Linux 使用 `python3 tests/demo_check.py build/os_server`。
