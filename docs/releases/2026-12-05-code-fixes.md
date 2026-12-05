# 2026-12-05 代码修复记录

基于组员已合并的 `eb3fe47ffb568cd5102e00c64187bbb07623c20f` 修复，分支为 `fix/course-review-1205`。取回的全部源码、样例和证据文件已按 Git blob 校验，并核对原提交的完整 tree；保留缓存、备份、续算、策略比较和作业取消功能。本次未制作课程报告或 PPT。

## 修复内容

1. 基础调度器恢复严格的高优先级队列优先、同级 FIFO，保持图块级非抢占和失败图块按原优先级重入队。删除会使等待约四秒的普通图块越过新高优先级图块的隐式 Aging。扩展版的 priority、fifo、round_robin 比较仍通过原扩展配置选择。
2. 实现演示管理员终止接口需要的 `ProcessDemo.terminate`：校验服务状态和 PID，经真实 C++ KILL 路径终止忙 worker；继续由服务端验证进程归属并负责回收、替换和重派。非法、已退出的 PID 返回可处理的错误。
3. 增加两项真实进程回归：`tests/strict_priority_check.py` 和 `tests/demo_termination_check.py`，接入 Python 构建及 CTest。演示终止回归保留真实 C++ 协议和 worker，只使用已有管道传输，覆盖权限、PID 输入、退出重派、唯一提交及独立预期像素。
4. 四客户端 TCP 演示测试归入 `--tcp`，使 `--test` 明确保持为非网络检查；原演示检查仍由完整 Linux/TCP CI 执行。
5. 添加独立 Linux 扩展 CI job，执行扩展完整套件；工作流配置本身不作为验收通过证据。

## 本次实际验证

- 两个新增回归先在原版上失败：高优先级一直排队，以及演示终止接口缺少方法；对应记录在 `evidence/review-20261205/`。
- Windows/UCRT g++，C++17，`-Wall -Wextra -Wpedantic -Werror`：`python build.py --test` 六个构建目标和 23 个测试入口完整通过，包含两项新回归。
- 扩展版四个目标严格构建成功，缓存／策略检查及两项新增回归通过。`python extensions/tools/build.py --test` 随后在 `extensions/tests/config_check.py` 的真实 TCP 请求处受环境限制中断：WinError 10013。后续扩展网络、续算联合检查未在本次完成，不标为通过。
- Python 语法、CI YAML 解析及 `git diff --check` 已检查。可选 CMake 配置尝试因本机缺少指定的 `mingw32-make.exe` 中断；本次使用不依赖 Make/Ninja 的 Python 构建，未宣称完成 CMake 构建。
- Linux 修复版完整验收仍待在 WSL 或本次分支的 Actions 执行；不沿用旧提交的 Linux 结果作为本次通过证明。

验收负责人后续在 Ubuntu/WSL 项目根目录运行：

```bash
python3 build.py --test --tcp
python3 extensions/tools/build.py --test
```

实际日志、源文件摘要及状态见 [verification.json](../../evidence/review-20261205/verification.json)。报告和 PPT 在周一会议后按组内决策推进。
