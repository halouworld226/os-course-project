#pragma once
#include "state.hpp"
#include "../../src/inode_fs.hpp"
#include <map>
#include <mutex>

namespace os_ext {
// Serializes checkpoint updates; InodeFs remains the sole image writer.
class Recovery {
public:
    explicit Recovery(InodeFs& disk);
    bool enabled() const { return enabled_; }
    void prepare(const std::string& id, Operation operation, bool high, unsigned tiles);
    void record(const std::string& id, const std::string& event);
    void forget(const std::string& id);
    std::vector<RecoveredJob> scan();
private:
    void save(const std::string& id, const ResumeState& state);
    InodeFs& disk_;
    bool enabled_;
    std::mutex mutex_;
    std::map<std::string, ResumeState> live_;
};
}
