# Scheduling policies

The extension build reads `OS_SCHED_POLICY` once when the scheduler starts.
Unset or empty selects `priority`; invalid values reject startup. Base builds
continue using the original two-priority scheduler.

| Value | Next queued tile |
| --- | --- |
| `priority` | Oldest high-priority tile, otherwise oldest normal tile |
| `fifo` | Oldest enqueue across both priorities |
| `round_robin` | One tile per ready job, rotating jobs irrespective of priority |

All policies schedule whole tiles at an idle worker. They never preempt running
tiles. Retries enter at the tail with a fresh monotonic enqueue sequence. FIFO
does not use timestamps, so equal millisecond times cannot change order.
Round robin preserves each job's enqueue order; newly ready jobs enter the end
of the rotation. Once a job has no queued tiles it leaves the rotation; a later
retry rejoins the end. Fairness concerns dispatch opportunities, not equal CPU
time or equal job completion time. Priority can starve normal work during an
unbounded high-priority stream.

`policy_queue.hpp` is C++17 and header-only. The scheduler must hold its existing
mutex around access. `push` is exception safe; `remove_job` supports rollback of
a partially admitted batch. Snapshot getters expose original high/normal queue
contents, not a prediction of global FIFO or round-robin dispatch order. The
task type must have nonthrowing moves and a nonnull `job` with immutable `id`.
Round-robin selection scans queued tasks, so its overhead grows with backlog.

## Verification and measurement

`extensions/tests/policy_check.cpp` checks literal dispatch orders, late high
arrivals, task boundaries, FIFO ties, retries, job rollback and sustained
round-robin fairness. Build with the repository's C++17 compiler.

Run three or more repetitions of every policy against the extension TCP server:

```powershell
python extensions/tools/compare_policies.py build-extensions/os_server.exe --output .local-deployment/policy-benchmark
```

The tool verifies the authenticated `EXTENSIONS` policy response, uses a fresh
image for each run, disables the block cache, keeps recovery enabled, rotates
policy execution order, and independently checks every result pixel. Raw JSON
contains full backend events and environment/executable hashes. CSV files give
per-job, per-run and policy summary values. Six independent clients send at
identical intended offsets, so admission of an earlier job does not delay later
requests. Actual offsets and lateness retain OS timing jitter. First-dispatch wait includes TCP and durable
admission; turnaround includes up to the polling/transport delay until complete
status is observed. Wall throughput excludes result-download verification.

The default has **zero artificial delay**. For an explicitly labeled scheduling
demonstration use `--delay-ms 30` and a different empty output directory. Such
results describe the delayed workload and must not be presented as natural
performance or as a universal ranking. The runner refuses to overwrite an
existing evidence directory.
