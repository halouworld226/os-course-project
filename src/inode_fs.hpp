#pragma once

#include "image.hpp"

#include <cstddef>
#include <filesystem>
#include <memory>
#include <string>
#include <vector>

// A fixed-size image with a superblock, redundant metadata banks, an inode table,
// a free-block bitmap, and linked data blocks. All paths are absolute.
class InodeFs {
public:
    struct Statistics {
        std::uint64_t capacity;
        unsigned used_inodes;
        unsigned free_blocks;
        unsigned data_blocks;
    };

    struct CacheStatistics {
        std::uint64_t hits = 0, misses = 0, disk_reads = 0;
        std::uint64_t evictions = 0, invalidations = 0;
        std::size_t entries = 0, capacity = 0;
    };
    struct InodeEntry {
        unsigned id, kind, parent;
        std::uint64_t size;
        unsigned blocks;
        std::string name;
    };

    explicit InodeFs(const std::filesystem::path& image,
                     std::uint64_t capacity = 128ULL * 1024 * 1024);
    ~InodeFs();
    InodeFs(const InodeFs&) = delete;
    InodeFs& operator=(const InodeFs&) = delete;

    void mkdir(const std::string& path);
    bool exists(const std::string& path) const;
    void write(const std::string& path, const Bytes& data);
    Bytes read(const std::string& path) const;
    std::vector<std::string> list(const std::string& path) const;
    void remove(const std::string& path);
    void remove_tree(const std::string& path);
    Statistics statistics() const;
    std::vector<InodeEntry> inode_entries() const;
    // Application data-block reads, not physical device I/O. Base builds disable caching.
    CacheStatistics cache_statistics() const;

private:
    struct State;
    std::unique_ptr<State> state_;
};
