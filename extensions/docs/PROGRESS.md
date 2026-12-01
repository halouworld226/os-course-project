# Execution ledger: extensions/docs/PLAN.md

- Approved: approach A, implementation explicitly requested.
- Ruling: work in requested checkout on feature/os-extensions; no extra worktree
  or repeated approval since user requested completing code here.
- Ruling: keep feature work uncommitted for review; no push or merge.
- Preflight: cache owns inode_fs, backup owns standalone tools, root owns recovery
  and scheduler integration; policy helper owns separate files only.
- Baseline: first rebuild attempted existing running executable; use separate
  build-baseline directory to avoid interrupting user's deployed service.

- Baseline complete: six targets and 22 test entrypoints passed, exit 0.
- Task 1 complete: LRU unit and actual filesystem RED->GREEN, base/extension
  isolation, reuse/overwrite/delete/disk-full/concurrency, bounded memory.
- Task 2 complete: offline backup/verify/restore, native exclusive image locks,
  SHA-256 and metadata checks. Initial 9 pass/1 platform skip.
- Task 3 complete: priority/FIFO/round-robin deterministic queue checks;
  independent timed TCP benchmark verifies 54 pixel-exact jobs per delay mode.
- Task 4 complete: actual server crash RED (original job absent on restart) to
  GREEN (two crashes, same job, old workers exited, unique commits/exact pixels).
  Prepared/all-tile/missing-commit/final-image/retry-exhaustion boundaries pass.
- Fresh review: found near-full startup rewrite, duplicate result allocation,
  backup publication race, and stale web ticket state.
- Final fixed: both disk-pressure cases reproduced RED, then GREEN by avoiding
  startup checkpoint writes and reusing a byte-verified existing result.
- Final fixed: actual HTTP original-ticket state RED->GREEN adapter added under
  extensions/integration; stale records from replaced image become unavailable.
- Final fixed: three backup race regressions RED->GREEN; private staged image is
  held under native lock through no-overwrite directory publication. 14 pass,
  one Windows symlink-creation-permission skip in the expanded backup suite.
- Final fixed: unknown checkpoint event accepted RED, then rejected GREEN;
  wrong job ID and event geometry also validated without altering bad image.
- Ruling: preserve unmarked legacy/half-created records rather than deleting
  unknown prior work. Cost: interrupted unacknowledged inputs may retain blocks;
  explicitly documented. They are not reported as accepted recoverable jobs.
- Ruling: process-crash recovery, not power loss/device-fault guarantees; Linux
  runtime and CMake path are not claimed verified by Windows direct-build tests.
- Task 5/final verification complete: after all review fixes, base six targets /
  22 entrypoints passed and extension four targets / 21 entrypoints passed.
  Backup sub-suite 14 pass, one explicit platform skip. Final binary benchmark
  18 runs / 108 exact outputs. Evidence indexed in WINDOWS-RESULTS.md.
- Final review findings resolved with failing-to-passing regressions. Source and
  binary hash manifests captured; leave code and evidence in requested checkout.
