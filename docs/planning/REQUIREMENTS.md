# Mandatory course requirements

Source: the supplied 2026 Chinese and English Operating Systems Course Project Guides. They describe the same requirements. This file is an implementation/acceptance checklist, not a replacement for the instructor's guide.

| ID | Requirement | Acceptance |
|---|---|---|
| R1 | Linux, C/C++ server/scheduler/workers/filesystem, client-server network access | Clean Linux build and real TCP clients |
| R2 | At least two simultaneous clients; ordinary users and administrator; server ownership checks | Concurrent alice/bob requests and forbidden cross-user access |
| R3 | Image tile IDs, coordinates, actual edge sizes, grayscale/invert, whole-image assembly | Independent serial pixel comparison, irregular dimensions |
| R4 | At least four real worker processes and IPC | Four busy distinct PIDs and actual pipe exchange |
| R5 | Normal/high non-preemptive tile dispatch, FIFO at each priority | Event order and queue snapshots with delayed workloads |
| R6 | Complete only after all unique valid tiles and final image are saved | Unique commits and result-marker/restart checks |
| R7 | Fixed-capacity inode disk, superblock/inodes/free bitmap/data area, nested directories, path resolution, create/delete/read/write/reclaim | Filesystem module tests, image layout documentation |
| R8 | Store input/job description/committed tiles/result inside filesystem; concurrent and disk-full correctness | Rollback, cleanup and normal-restart export checks |
| R9 | Administrator kill and terminal kill of a busy worker; reap, replace and retry original priority; preserve valid tiles | Both recovery methods, exact output and execution events |
| R10 | Real pixel canvas with waiting/running/complete/retried states | Web acceptance and visual inspection |
| R11 | Ready queues, PID timeline, per-attempt dispatch/end/outcome and exit/requeue/redispatch sequence | Queue/event validation and UI inspection |
| R12 | Reproducible build/run, dependencies, demo accounts, sample jobs, filesystem initialization, serial reference and failure event evidence | Clean extracted package acceptance |

Optional: LRU block cache, whole-disk backup/restore, server-crash job resumption and scheduling policy comparison. These are not conditions for the base implementation.

Team submission also requires an English report and English slides containing architecture, core structures, scheduling/recovery, disk layout, test results, limits and member contributions. The supplied report template has Introduction, Implementation Details, Execution Instruction and Result Presentation sections. Names, contributions and live demonstration evidence must be verified by the team.
