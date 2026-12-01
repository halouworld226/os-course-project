# Data-block LRU cache

`block_cache.hpp` is a self-contained C++17 header with fixed 4096-byte values,
an LRU list, and a block-number index. It requires caller-owned synchronization;
`InodeFs` holds its existing mutex for every cache operation and statistics read.

Build the core with `-DOS_EXTENSIONS` to enable integration. `OS_CACHE_BLOCKS`
sets the per-image block capacity (default 256, permitted range 0..65536).
Zero disables storage and leaves the original direct reads in place. Invalid
values fail explicitly when opening an image. Values allocate lazily, and the
65536-block maximum bounds payload storage to 256 MiB plus container overhead.
Base builds ignore the environment variable and never cache data.

Only aligned reads within the data region use the cache. A chain-link read
fetches its complete 4096-byte block, allowing the payload read to reuse it.
The superblock and both large metadata banks bypass caching. Writes invalidate
all overlapping data entries **before** seeking or writing, including writes
that later fail. Freed blocks may remain cached, but rewriting a reused block
invalidates it before its new bytes can become visible. Atomic allocation and
metadata-bank publication retain their original behavior.

`InodeFs::cache_statistics()` returns a synchronized cumulative snapshot:

- `hits` / `misses`: cache lookups (chain-link and payload reads each count).
- `disk_reads`: successful application data-region read calls; these are **not**
  physical device reads, since the C runtime and operating system may buffer IO.
- `evictions`: capacity-driven removals; `invalidations`: cached entries removed
  before writes; `entries` / `capacity`: current block occupancy and limit.

Counters start at zero for each opened image. Base and disabled builds still
count direct data read calls, while cache counters remain zero. The current
two-pass chain/payload reader may thrash for a file larger than the cache; bounded
memory and correct results take precedence over claiming universal speedups.

The standalone and real-image checks live in `extensions/tests/cache_check.cpp`.
Compile it with `src/inode_fs.cpp` and `-DOS_EXTENSIONS`, then pass a fresh output
directory. Compile without that macro to check base isolation, or use
`-DCACHE_UNIT_ONLY` without `src/inode_fs.cpp` to check the header alone.
