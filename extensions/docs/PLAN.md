# OS Extensions Implementation Plan

**Goal:** Implement and validate four independently maintained extensions on Windows.
**Architecture:** Extension modules with small existing-core hooks, opt-in build.
**Tech Stack:** C++17, Python 3 standard library, TDM-GCC Windows wrapper.
**Spec:** extensions/docs/DESIGN.md

## Global Constraints
- Preserve current directory, user materials and demo data; feature branch only.
- Base executable behavior unchanged by default; separate extension output/data.
- All recovery state is in disk.img; no restart resubmission with a new job ID.
- No online backup or power-loss guarantee; real process and network checks.

## Review Focus
- Interrupted admission and final publication must remain recoverable or rejected.
- A reused disk block must never return stale cache bytes.
- Failed/corrupt restore must not replace a usable destination.
- Repeated server crashes must not reset attempt identity or duplicate commits.
- Existing account ownership must survive recovery and backup/restore.

## Tasks
1. LRU: extensions/cache + inode_fs hooks + unit/integration tests. RED then GREEN.
2. Backup: extensions/backup + standalone CLI + lock/hash/rollback tests. RED then GREEN.
3. Policies: extensions/scheduling + scheduler hooks + order tests and benchmark.
4. Recovery: extensions/recovery + JobStore/JobService/scheduler startup hooks;
   test actual process death first, then implement checkpoints and resumption.
5. Separate build/run/verify tools and docs; base regression and extension suite.
6. Fresh whole-change review, fix important findings with regression evidence.

Tasks 1 and 2 are independent and delegated using dispatching-parallel-agents.
Task 3 policy helper can proceed independently; root owns scheduler integration
and recovery to avoid overlapping edits. All changes remain uncommitted until
verification and review; no remote push is part of this task.
