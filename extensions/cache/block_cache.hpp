#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <list>
#include <unordered_map>
#include <utility>

namespace os_extensions {

// The caller owns synchronization; InodeFs uses its existing image mutex.
class BlockCache {
public:
    using Block = std::array<std::uint8_t, 4096>;
    struct Statistics {
        std::uint64_t hits = 0, misses = 0, evictions = 0, invalidations = 0;
        std::size_t entries = 0, capacity = 0;
    };
    explicit BlockCache(std::size_t capacity) { stats_.capacity = capacity; }
    BlockCache(const BlockCache&) = delete;
    BlockCache& operator=(const BlockCache&) = delete;

    // Returned data remains valid until the next mutation. Lookup updates recency.
    const Block* lookup(unsigned block) {
        auto found = index_.find(block);
        if (found == index_.end()) { ++stats_.misses; return nullptr; }
        ++stats_.hits;
        recent_.splice(recent_.begin(), recent_, found->second);
        return &found->second->second;
    }
    void insert(unsigned block, const Block& data) {
        if (!stats_.capacity) return;
        auto found = index_.find(block);
        if (found != index_.end()) {
            found->second->second = data;
            recent_.splice(recent_.begin(), recent_, found->second);
            return;
        }
        if (recent_.size() == stats_.capacity) {
            index_.erase(recent_.back().first);
            recent_.pop_back();
            ++stats_.evictions;
            stats_.entries = recent_.size();
        }
        recent_.emplace_front(block, data);
        try { index_.emplace(block, recent_.begin()); }
        catch (...) { recent_.pop_front(); throw; }
        stats_.entries = recent_.size();
    }
    void invalidate(unsigned block) {
        const auto found = index_.find(block);
        if (found == index_.end()) return;
        recent_.erase(found->second);
        index_.erase(found);
        ++stats_.invalidations;
        stats_.entries = recent_.size();
    }
    Statistics statistics() const { return stats_; }
private:
    Statistics stats_;
    using Entries = std::list<std::pair<unsigned, Block>>;
    Entries recent_;
    std::unordered_map<unsigned, Entries::iterator> index_;
};

} // namespace os_extensions
