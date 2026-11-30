# Linux acceptance build, 2026-11-30

Implements the mandatory base program and supplies source/tests/samples. Windows and Ubuntu WSL 2 strict builds and acceptance checks passed, including actual TCP/HTTP clients and external Linux worker termination. Live browser visuals still require manual confirmation. CHECKPOINT.md records actual evidence and limits.

- Accepted web jobs promptly reach the shared scheduler, including a third high-priority arrival behind two normal jobs.
- Owner-filtered LIST discovers completed jobs from the inode image. Binding reconciles fast completion/import races without duplicate tickets.
- IDs are bound before polling. Idempotent reads retry transient busy/transport errors; side-effecting commands are not replayed automatically.
- Canvas state includes undispatched tiles, running tiles and retry borders. Actual pixel requests have bounded concurrency, retries and logout cancellation.
- Synchronous CLI processing is not cut off by the former 10/15-second completion limits.
- Overload-peer disconnects are isolated from the accept loop. Linux sockets use atomic close-on-exec flags.
- Completion/cleanup ownership starts before scheduler admission, with FIFO handshake and reserved future capacity. Incomplete files are reclaimed; terminal diagnostics are bounded and excluded from ACTIVE.
- Added regression/acceptance checks, serial comparisons, external process termination, HTTP parser and actual HTTP/TCP tests, Linux CI, sample images and English design/protocol/demo documentation.

An independent review found six principal defect classes, followed by repairs and complete Windows/clean-extraction/Linux suites. A final fresh review found no Critical/Important blocker. Two minor preview cleanup details were then corrected: failed jobs stop requesting reclaimed tiles, and job selection cancels the previous preview queue. JavaScript syntax/module checks pass; the C++/Python backend and tests are unchanged from Linux acceptance. Specific descriptor-race interleavings and thread-creation failure were not directly injected. No optional cache, backup or server-crash resumption guarantee is claimed.
