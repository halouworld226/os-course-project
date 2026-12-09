# Client/server and worker protocol

All payloads are a four-byte unsigned big-endian length followed by exactly that many bytes, limited to 16 MiB. Request/authentication lines are ASCII with LF and at most 127 characters before LF. One request is served per TCP connection; session mode serves consecutive requests on one stdin/stdout pipe. Responses are `OK\n` or `ERR\n`, followed by one payload frame. Errors deliberately keep detailed diagnostics in the server log.

TCP requires `AUTH username password\n` before the command. Preconfigured users are alice, bob and admin, password demo123. A single pipe request may omit AUTH for local developer/admin access; the web bridge always supplies the actual signed-in user. Ordinary users can submit and access their own jobs. Admin can access all jobs and control the shared scheduler.

| Command | Request payload | Successful response |
|---|---|---|
| `SUBMIT GRAYSCALE[ HIGH][ FAULT]` / `SUBMIT INVERT...` | P6 PPM | Job ID after persisted completion |
| `ENQUEUE GRAYSCALE...` / `ENQUEUE INVERT...` | P6 PPM | Job ID after admission; poll STATUS |
| `STATUS job-id` | None | JSON: state, operation, priority, dimensions, unique completion count, attempt events |
| `GET job-id` | None | Persisted final P6 PPM, only after completion marker |
| `SOURCE job-id` | None | Original P6 PPM, only after completion marker; owner or admin |
| `TILE job-id tile-id` | None | P6 PPM for a committed tile |
| `LIST` | None | Committed job IDs and owners, filtered by authenticated user |
| `ACTIVE` | None | Admin-only currently queued/running jobs |
| `QUEUES` | None | Admin-only ordered high/normal tile queues and currently busy workers |
| `INODES` | None | Admin-only disk layout, inode and data-block counts, and allocated entries with names, sizes and block counts |
| `CANCEL job-id` | None | Owner or admin. Returns the cancelled STATUS snapshot after subtree cleanup. Repeating within terminal history returns the same snapshot. Completed, publishing, failed and unknown jobs return ERR. |
| `REMOVE job-id` | None | Owner or admin. Deletes a completed job's inode subtree and saved image; running jobs must use CANCEL first. |
| `KILL pid` | None | Admin-only termination of a busy worker belonging to this server |
| `CONFIG` | None | Admin-only JSON with current `delay_ms` |
| `DELAY milliseconds` | None | Admin-only change to future dispatched tiles, integer 0..2000; returns current config |

Flags may appear in either order, once each. Unknown operations, flags, credentials and malformed IDs are rejected. FAULT intentionally terminates one owned worker so the normal failure path can be demonstrated. It does not simulate a completed tile.

The most recent 16 failed or cancelled jobs remain queryable during the server run. Each keeps at most its last 64 events, with `events_truncated=true` when earlier events were discarded. ACTIVE excludes both terminal states. CANCEL and the last unique tile commit are serialized by the scheduler mutex. After cancellation, queued tiles are removed and in-flight replies are discarded. No worker is terminated. Completed job histories remain in the inode image. A synchronous SUBMIT waits for completion and has no artificial image-processing deadline in the provided client; ordinary connection/read operations retain a 30-second timeout.

Workers are subprocesses of the same C++ executable (`--worker`). Parent-to-worker payload is one operation byte, two big-endian delay bytes and RGB bytes for a single tile; worker-to-parent payload contains processed RGB bytes. A delay of 0..2000 is sampled by the scheduler at dispatch; internal value 2001 preserves the environment delay for direct legacy Worker calls. Server and workers must come from the same build. Grayscale is `(299*r + 587*g + 114*b + 500) / 1000` using integer division, and inversion is `255 - channel`. Only full expected-length output is accepted. Pipe EOF/error triggers worker reaping and retry of its original-priority tile. A completion callback persists pixels before emitting the unique commit event.
