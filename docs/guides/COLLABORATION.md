# 四人协作操作说明

日常开发使用仓库 clone，main 为共享基线，各模块用 feature/scheduler、feature/storage、feature/ui、feature/integration。具体分工与运行方法见 [README.md](../../README.md)。源码 ZIP 可用于运行和提交留档，分支、提交和 PR 在 Git 克隆目录操作。

## 第一次接手

1. 接受协作邀请，clone 仓库并先运行 Linux 完整测试。
2. 认领模块，在最新 main 上创建自己的 feature 分支。
3. 阅读对应源码、现有测试和 checkpoint，保存实际复跑结果与英文说明。

```bash
git clone https://github.com/halouworld226/os-course-project.git
cd os-course-project
git switch main
git pull --ff-only
git switch -c feature/scheduler
python3 build.py --test --tcp
```

分支名替换为自己负责的模块。若本地分支已存在，使用 `git switch feature/scheduler`；不要再次执行 -c。

## 每次开始工作

先检查 `git status`，提交或妥善保存自己的未提交改动，再同步：

```bash
git fetch origin
git switch feature/scheduler
git merge origin/main
```

涉及接口时先和调用方确认。冲突按两边实际逻辑处理，和修改同一文件的组员共同核对。

## 提交与 PR

```bash
git status
git add src/job_scheduler.cpp tests/shared_scheduler_check.cpp
git commit -m "Fix priority dispatch after worker recovery"
git push -u origin feature/scheduler
```

文件和描述按本次实际改动填写。GitHub PR 目标为 main、来源为本人分支，写明：触发问题、最终变化、实际测试命令及结果、未验证项。另一名组员审查后合并；合并后各成员再同步 origin/main。

全组共用语义清楚的模块接口与项目数据格式。现有基础实现已经可以进入复测／演示准备；贡献应记录实际完成的模块理解、必要修正、测试和文档工作。

## 交付前核对

- 运行 Linux 完整测试和人工网页流程，保存真实日志／截图。
- 对照 REQUIREMENTS.md 逐条核实，明确选做项和限制。
- 报告与 PPT 使用英文，描述与代码一致，成员贡献按真实情况填写。
- 提交列表只含源码、必要样例、文档与证据；构建目录、运行镜像、缓存和本地会话不提交。
- 用 GitHub Code → Download ZIP 获取 main 的当前展开源码；以仓库实际提交为版本依据。
