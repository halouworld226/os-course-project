# Submission Release Implementation Plan

> Execute continuously in this session. User authorized implementation and final source ZIP without another approval pause.

**Goal:** Deliver a reproducible source package meeting all mandatory OS course requirements, with truthful verification evidence and explicit remaining limits.

**Architecture:** Retain the C++17 server, shared four-process scheduler, framed TCP/pipe protocol and custom inode disk image. Python standard library supplies the web UI and independent acceptance tests. Fix observed defects rather than adding optional scope.

**Tech Stack:** C++17, Python 3.9+, native Linux/Windows process and socket APIs, HTML/CSS/JavaScript.

**Spec:** REQUIREMENTS.md, transcribed from the Chinese and English course guides supplied on 2026-11-26.

## Global Constraints

- Linux execution is mandatory; C/C++ implements server, scheduler, workers and custom filesystem.
- At least two simultaneous network clients and at least four real workers.
- Normal/high tile priorities, FIFO within each priority, non-preemptive dispatch.
- Both administrator termination and OS-terminal termination must recover affected uncommitted tiles at their original priority.
- Only valid complete tiles count once. Preserve previously committed tiles.
- Fixed disk image includes superblock, inode table, free-block bitmap and data blocks. Store inputs, job descriptions, tiles and results inside it.
- Nested directories, read/write/create/delete, allocation/reclamation, concurrent protection, disk-full handling and normal-restart export.
- Actual canvas pixels, queues/PIDs and execution-attempt history. Server checks demo user roles and ownership.
- No invented Linux/network/browser test success, screenshots or performance figures.

## Review Focus

- Two clients submit and poll while a worker is externally killed.
- Submission/storage failure must release unfinished job resources and keep existing results valid.
- Disconnects, malformed frames and oversized HTTP bodies must not make subsequent valid requests unusable.
- Restarted UI must discover persisted jobs and enforce the same owner checks as the backend.
- Clean extraction on a different machine must build and run without local absolute paths or stale binaries.

## Checkpoint 1: Baseline and requirement coverage
- [ ] Record current revision and clean baseline; run strict native tests.
- [ ] Confirm Linux/runtime/network capabilities and record actual limitations.
- [ ] Audit server, scheduler, storage and web routes against REQUIREMENTS.md.

## Checkpoint 2: Correctness fixes
- [ ] For each concrete defect, add a focused regression, observe failure, implement the smallest repair, then rerun affected checks.
- [ ] Audit protocol framing, job lifecycle, persistence and permission boundaries.

## Checkpoint 3: End-to-end acceptance
- [ ] Add real HTTP/TCP acceptance with concurrent clients, priority, administrator kill, external kill, serial pixel reference and restart.
- [ ] Add Linux CI and clean-build commands so the target platform check is repeatable.
- [ ] Exercise browser UI when a listening runtime is available; preserve exact status if blocked.

## Checkpoint 4: Review and release documentation
- [ ] Fresh independent whole-change review and fix major findings.
- [ ] Update README, protocol/storage/demo instructions and requirement/evidence matrix.
- [ ] Include sample generation, reproducible acceptance commands and limits. Report/PPT are separate team deliverables, not fabricated software evidence.

## Checkpoint 5: Final archive
- [ ] Build and test from a newly extracted clean ZIP, excluding git/build/data/cache files and the old nested ZIP.
- [ ] Record SHA-256 and final verification results in CHECKPOINT.md.
- [ ] Save and deliver the actual source archive and summarize any mandatory requirement still unverified.
