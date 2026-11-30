# Release candidate, 2026-11-30

Implements the mandatory base program and supplies source/tests/samples. This is a candidate: Linux execution, actual TCP/HTTP connectivity and live browser visuals remain unverified in the producing environment. CHECKPOINT.md records actual evidence and limits.

- Accepted web jobs promptly reach the shared scheduler, including a third high-priority arrival behind two normal jobs.
- Owner-filtered LIST discovers completed jobs from the inode image. Binding reconciles fast completion/import races without duplicate tickets.
- IDs are bound before polling. Idempotent reads retry transient busy/transport errors; side-effecting commands are not replayed automatically.
- Canvas state includes undispatched tiles, running tiles and retry borders. Actual pixel requests have bounded concurrency, retries and logout cancellation.
- Synchronous CLI processing is not cut off by the former 10/15-second completion limits.
- Overload-peer disconnects are isolated from the accept loop. Linux sockets use atomic close-on-exec flags.
- Completion/cleanup ownership starts before scheduler admission, with FIFO handshake and reserved future capacity. Incomplete files are reclaimed; terminal diagnostics are bounded and excluded from ACTIVE.
- Added regression/acceptance checks, serial comparisons, external process termination, HTTP parser and actual HTTP/TCP tests, Linux CI, sample images and English design/protocol/demo documentation.

An independent review found six principal defect classes, followed by one repair pass and a full strict Windows non-network suite. Linux descriptor behavior and direct thread-creation failure injection were not observed here. No optional cache, backup or server-crash resumption guarantee is claimed.
