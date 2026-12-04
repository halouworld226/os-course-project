# System design

## Architecture and ownership

The mandatory computation/storage core is C++17. A TCP request has one authenticated identity and one command; up to eight connection handlers may run concurrently. JobService validates images, assigns IDs, persists inputs/descriptions/owners, admits jobs to one shared scheduler and publishes final results. A Python standard-library bridge supplies HTTP sessions and a browser interface. Its image conversion is only for display; grayscale/inversion, worker IPC, dispatch and inode storage remain C++ operations.

The default pipe-backed web mode is useful for development and exercises the same C++ commands. The recommended course demonstration uses the C++ TCP service and separate HTTP clients as described in DEMO.md. A pipe pass alone does not verify simultaneous network connections.

## Data structures and dispatch

SharedScheduler has two deques of tile tasks, four Worker slots, four coordinating threads, a condition variable and a mutex. A task references its job and tile ID. A job owns the immutable source, operation, priority, tile geometry, per-tile attempt counts and committed flags, an assembled result image, events and a completion promise. The busy map identifies each currently dispatched job/tile/attempt by actual worker PID.

Each idle slot takes the head of the high-priority queue, or the normal queue if no high task is ready. Enqueue order is preserved within each priority, including retried tiles being placed at the tail of their original-priority queue. Running tiles finish without preemption. Linux schedules CPU time; this application schedules tile ownership.

Workers are actual invocations of the C++ executable's `--worker` mode, started with posix_spawn on Linux and CreateProcess on Windows. Length-framed pipes carry one operation byte and RGB data, then processed RGB bytes. A worker processes one tile at a time. Windows inheritance uses an explicit allowed-handle list. Linux pipe/image descriptors use close-on-exec; accepted sockets use atomic SOCK_CLOEXEC/accept4 flags to prevent inheritance during replacement.

## Result publication and failure

Full expected-length worker output is required. Under the scheduler mutex, each unique tile is persisted, copied into the result and marked committed. Only then is the tile completion event emitted. A failed pipe/process triggers reaping, an exit event, original-priority requeue, replenishment of the slot and a new attempt. After three unsuccessful attempts the job fails. Already committed tiles remain valid and do not contribute a second time to the count.

The completion/cleanup task is created before scheduler admission. An admission handshake preserves submission FIFO; the future container reserves its eight-job capacity before use. Startup/admission failures reclaim the incomplete inode subtree. After all tiles commit, finalization saves the result and then the completion marker/status. The live entry is removed only after publication. Terminal failure cleanup removes its files and retains bounded diagnostic history (16 jobs, last 64 events per job); ACTIVE contains only live work. Completed histories remain in the image.

Administrator KILL accepts only a PID in this server's busy map. External `kill -9` on a busy Linux worker reaches the same pipe-error/reaping path. It is not necessary to trust a synthetic failure flag. The optional FAULT flag itself terminates an owned process and invokes that path.

## Filesystem and locking

STORAGE.md documents the exact disk layout: superblock, alternating checksummed metadata banks containing an inode table/free-block bitmap, and 4096-byte linked data blocks. Each file data block has 4092 payload bytes. Tile files are separate files, so block rounding is included in actual capacity usage. Paths resolve parent/name pairs in the inode table. All job content lives under `/jobs/JOB_ID` in the image.

Filesystem operations serialize their metadata/data access; JobStore serializes multi-file job operations. Scheduler commits run under its scheduling mutex before acquiring JobStore/filesystem locks. Event callbacks take the live-job mutex. Request paths do not acquire the scheduler mutex while holding live-job/store locks. A separate submission mutex serializes admission, and is released before synchronous completion waits. One process owns an exclusive image lock; two servers cannot modify one image concurrently.

Writes allocate fresh blocks before replacing metadata. Insufficient capacity rejects the write without modifying the old mapping. Unfinished-job cleanup recursively returns its blocks/inodes in one metadata transaction. Downloads require a completion marker written after the final image. Normal shutdown/reopen is supported. Checksums and alternating metadata are not a claim of device-fault or power-loss durability.

## Web consistency and visualization

An accepted web job uses a stable ticket. Up to eight polling tasks immediately enqueue accepted jobs in C++; there is no two-thread FIFO bottleneck hiding high-priority arrivals. The returned C++ ID is bound before the first status request. LIST discovers completed jobs and owners directly from the inode image; binding and import reconciliation remove synthetic duplicates while preserving the submitted ticket. Idempotent reads retry transient busy/transport errors. Side-effecting submission/termination commands are never automatically replayed after an ambiguous disconnect.

The canvas derives the complete grid from image dimensions, including undispatched edge tiles. Actual execution events determine waiting/running/complete states and retry borders. Committed tile pixels come from C++ TILE responses, and the final preview from GET. Preview requests are limited to two concurrent loads and failed loads retry; logout cancels queued requests. Queues, attempt tables and timelines use backend IDs, PIDs and timestamps.

## Evidence and scope

The tests compare output against a separate serial implementation, reject invalid framing/images/paths/owners, exercise actual worker termination and storage exhaustion, and reopen completed jobs. tests/acceptance.py produces event evidence only after its checks pass. tests/http_network_check.py establishes actual HTTP and TCP connections when the execution environment allows them. The HTTP parser harness is explicitly in-memory and does not replace that network check.

CHECKPOINT.md records which checks actually ran for this release. Linux execution and browser visual verification must be supported by actual target-environment results. Optional LRU cache, whole-disk backup/restore, server-crash resumption, extra policies and public Internet deployment are outside this base release.
