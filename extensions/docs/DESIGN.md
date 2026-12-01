# OS extensions: approved approach A

User authorized implementation of the proposal in conversation on 2026-12-01.
Keep extension algorithms in extensions/ and use small explicit hooks in src/.
Keep C++17 core, Python standard library tools, four real workers, 64x64 tiles,
existing protocol/authentication, priority FIFO default and base builds working.

## Boundaries

- LRU: configurable 4096-byte data-block read cache; writes invalidate affected
  entries. Counters distinguish application disk reads from physical device IO.
- Backup: offline exclusive image lock, complete image plus SHA-256 manifest,
  verify before replacement, preserve old destination. No online snapshot claim.
- Scheduling: priority FIFO (default), global FIFO, per-job round robin; no tile
  preemption. Compare identical sources/arrival schedules, four workers, multiple
  runs; publish raw JSON and CSV with timing and environment.
- Recovery: accepted descriptors, attempts and committed tiles live in disk.img.
  Restart discovers accepted incomplete jobs, keeps IDs/owners, loads valid tile
  results and dispatches missing tiles only. Whole-process termination, not power
  loss/device corruption. Invalid records fail explicitly; no silent fresh job.
- Separate extension executable, data directories, scripts, tests and docs.

## Integration contracts

InodeFs owns block-cache consistency under its existing mutex. Recovery gets
controlled access through JobStore methods, never a second writer to the image.
Scheduler admission accepts restored tiles and attempt state; completed tiles
seed the result and counter without being dispatched. Durable attempt records
precede dispatch; tile files are the authoritative committed output. Recovery
does not inject FAULT again. Final status remains the last publication marker.
Resume order preserves persisted job admission order; running tiles at crash are
retried, and global historical OS dispatch order is not claimed reproducible.
Backup metadata and hashes are outside the image; all computation recovery state
is inside it. Backup of an unfinished offline image can later be resumed.

## Verification

First run the original 22 Windows checks in a new output directory. Add failing
behavior tests for each feature, then implement and verify them. Finally run the
original suite with extensions disabled, extension suite, real TCP/HTTP flows,
crash/restart, corrupt backup refusal, disk pressure and policy benchmarks.
Fresh review checks crash windows, stale cache blocks, backup locking/rollback,
starvation/round-robin behavior and authorization. Do not claim Linux execution.

## Alternatives

A (chosen): independent extension modules with small shared-core hooks.
B (rejected): copied complete core; simpler isolation but permanent duplicate
maintenance. Work stays in the user's requested checkout on a feature branch.
