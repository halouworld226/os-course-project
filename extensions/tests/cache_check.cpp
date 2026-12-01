#include "../cache/block_cache.hpp"
#ifndef CACHE_UNIT_ONLY
#include "../../src/inode_fs.hpp"
#endif

#include <atomic>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

void unit_tests() {
    using os_extensions::BlockCache;
    BlockCache cache(2);
    BlockCache::Block a{}, b{}, c{};
    a.fill(11); b.fill(22); c.fill(33);
    require(!cache.lookup(1), "cold block must miss");
    cache.insert(1, a);
    cache.insert(2, b);
    const auto* first = cache.lookup(1);
    require(first && *first == a, "inserted 4096-byte block must hit");
    cache.insert(3, c);
    require(!cache.lookup(2), "LRU insertion must evict the untouched block");
    require(cache.lookup(1) && cache.lookup(3), "recently used blocks must survive eviction");
    cache.insert(1, b);
    require(*cache.lookup(1) == b, "replacing cache entry must replace all bytes");
    cache.invalidate(1);
    require(!cache.lookup(1), "invalidated block must miss");
    auto stats = cache.statistics();
    require(stats.entries == 1 && stats.capacity == 2 && stats.evictions == 1 && stats.invalidations == 1,
            "cache counters and bounded occupancy must match operations");
    for (unsigned i = 0; i < 100; ++i) cache.insert(i, a);
    require(cache.statistics().entries == 2, "many insertions must stay bounded");
    BlockCache disabled(0);
    disabled.insert(1, a);
    require(!disabled.lookup(1) && disabled.statistics().entries == 0, "zero capacity must disable storage");
    std::cout << "PASS standalone LRU order, payload, replacement, invalidation, bounds, disabled\n";
}

#ifndef CACHE_UNIT_ONLY
void set_capacity(const char* value) {
#ifdef _WIN32
    _putenv_s("OS_CACHE_BLOCKS", value);
#else
    setenv("OS_CACHE_BLOCKS", value, 1);
#endif
}

void integration_tests(const std::filesystem::path& directory) {
    std::filesystem::create_directories(directory);
    const Bytes a(4092 * 3 + 7, 11), b(a.size(), 22), c(a.size(), 33);
#ifdef OS_EXTENSIONS
    set_capacity("8");
    {
        InodeFs fs(directory / "cached.img", 4 * 1024 * 1024);
        fs.write("/a", a);
        auto before = fs.cache_statistics();
        require(before.entries == 0, "metadata writes must not populate data cache");
        require(fs.read("/a") == a, "cold file read bytes");
        auto cold = fs.cache_statistics();
        require(cold.disk_reads - before.disk_reads == 4 && cold.misses - before.misses == 4,
                "chain traversal and payload must share exactly four fetched blocks");
        require(cold.hits - before.hits == 4 && cold.entries == 4, "payload must hit blocks cached by chain traversal");
        require(fs.read("/a") == a, "warm file read bytes");
        auto warm = fs.cache_statistics();
        require(warm.disk_reads == cold.disk_reads && warm.hits - cold.hits == 8, "warm read must perform no data disk reads");
        fs.write("/a", b);
        require(fs.read("/a") == b, "atomic overwrite must return new bytes");
        fs.write("/reuse", c); // Reuses the old /a physical blocks.
        require(fs.read("/reuse") == c, "reused physical blocks must not return stale overwritten bytes");
        require(fs.cache_statistics().invalidations >= 4, "physical writes must invalidate reused cached blocks");
        fs.remove("/reuse");
        fs.write("/after-delete", a);
        require(fs.read("/after-delete") == a, "deleted blocks reused by another inode must return fresh bytes");
        fs.mkdir("/tree");
        fs.write("/tree/child", c);
        require(fs.read("/tree/child") == c, "subtree file read");
        fs.remove_tree("/tree");
        fs.write("/after-tree", b);
        require(fs.read("/after-tree") == b, "recursive delete followed by block reuse must be fresh");
        const auto original = fs.read("/a");
        bool failed = false;
        try { fs.write("/a", Bytes(4 * 1024 * 1024, 99)); }
        catch (const std::runtime_error&) { failed = true; }
        require(failed && fs.read("/a") == original, "failed atomic overwrite must preserve cached original file");
        fs.write("/shared", a);
        std::atomic<bool> valid{true};
        std::vector<std::thread> threads;
        for (unsigned t = 0; t < 4; ++t) threads.emplace_back([&, t] {
            try {
                for (unsigned i = 0; i < 8; ++i) {
                    if (t == 0) fs.write("/shared", i % 2 ? a : b);
                    else { auto bytes = fs.read("/shared"); if (bytes != a && bytes != b) valid = false; }
                }
            } catch (...) { valid = false; }
        });
        for (auto& thread : threads) thread.join();
        require(valid, "concurrent readers and writer must observe complete old or new files");
        require(fs.cache_statistics().entries <= 8, "integrated cache must stay within configured capacity");
    }
    {
        InodeFs fs(directory / "cached.img");
        require(fs.cache_statistics().entries == 0, "opening metadata banks must not populate data cache");
        require(fs.read("/after-delete") == a, "persisted file must survive reopen with fresh cache");
    }
    set_capacity("2");
    {
        InodeFs fs(directory / "bounded.img", 4 * 1024 * 1024);
        fs.write("/a", a);
        require(fs.read("/a") == a && fs.read("/a") == a, "file larger than cache must remain correct");
        require(fs.cache_statistics().entries == 2 && fs.cache_statistics().evictions > 0, "small integrated cache must evict");
    }
    {
        InodeFs fs(directory / "lru.img", 4 * 1024 * 1024);
        fs.write("/one", Bytes{1}); fs.write("/two", Bytes{2}); fs.write("/three", Bytes{3});
        require(fs.read("/one") == Bytes{1} && fs.read("/two") == Bytes{2}, "fill real block cache");
        require(fs.read("/one") == Bytes{1} && fs.read("/three") == Bytes{3}, "touch first block before inserting third");
        const auto before = fs.cache_statistics();
        require(fs.read("/one") == Bytes{1} && fs.cache_statistics().disk_reads == before.disk_reads,
                "real image LRU must retain touched first block");
        require(fs.read("/two") == Bytes{2} && fs.cache_statistics().disk_reads == before.disk_reads + 1,
                "real image LRU must evict untouched second block");
    }
    set_capacity("0");
    {
        InodeFs fs(directory / "disabled.img", 4 * 1024 * 1024);
        fs.write("/a", a);
        require(fs.read("/a") == a, "disabled read bytes");
        const auto before = fs.cache_statistics();
        require(fs.read("/a") == a, "disabled repeated read bytes");
        const auto after = fs.cache_statistics();
        require(after.capacity == 0 && after.entries == 0 && after.hits == 0 && after.disk_reads > before.disk_reads,
                "zero capacity must perform disk reads without caching");
    }
    for (const auto* value : {"invalid", "-1", "1.5", "65537", "9999999999999999999999999"}) {
        set_capacity(value);
        bool rejected = false;
        try { InodeFs fs(directory / "invalid.img", 4 * 1024 * 1024); }
        catch (const std::runtime_error&) { rejected = true; }
        require(rejected, "invalid or excessive cache configuration must fail explicitly");
    }
#ifdef _WIN32
    _putenv_s("OS_CACHE_BLOCKS", "");
#else
    unsetenv("OS_CACHE_BLOCKS");
#endif
    {
        InodeFs fs(directory / "default.img", 4 * 1024 * 1024);
        fs.write("/a", a);
        require(fs.read("/a") == a && fs.cache_statistics().capacity == 256, "unset configuration must enable default cache");
    }
    std::cout << "PASS InodeFs cold/warm reads, chain sharing, overwrite, reuse, deletion, failed write, concurrent read/write, reopen, LRU, limits, configuration\n";
#else
    set_capacity("invalid"); // The base executable must not interpret extension settings.
    InodeFs fs(directory / "base.img", 4 * 1024 * 1024);
    fs.write("/a", a);
    require(fs.read("/a") == a, "base read bytes");
    const auto before = fs.cache_statistics();
    require(fs.read("/a") == a, "base repeated read bytes");
    const auto after = fs.cache_statistics();
    require(after.capacity == 0 && after.entries == 0 && after.hits == 0 && after.disk_reads > before.disk_reads,
            "base build must stay uncached and ignore OS_CACHE_BLOCKS");
    std::cout << "PASS base InodeFs uncached reads and extension-setting isolation\n";
#endif
}
#endif

int main(int argc, char** argv) {
    try {
        unit_tests();
#ifndef CACHE_UNIT_ONLY
        require(argc == 2, "usage: cache_check OUTPUT_DIRECTORY (use a fresh directory)");
        integration_tests(argv[1]);
#else
        (void)argc; (void)argv;
#endif
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL " << error.what() << '\n';
        return 1;
    }
}
