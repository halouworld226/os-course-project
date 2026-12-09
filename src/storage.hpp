#pragma once

#include "image.hpp"
#include "inode_fs.hpp"
#ifdef OS_EXTENSIONS
#include "../extensions/recovery/checkpoint.hpp"
#endif

#include <cstdint>
#include <filesystem>
#include <string>
#include <mutex>
#include <utility>

class JobStore {
public:
    explicit JobStore(std::filesystem::path root);

    std::string create_job(const Bytes& source, const std::string& job_description,
                           const std::string& owner = "admin");
    void save_tile(const std::string& job_id, unsigned tile_id, const Bytes& pixels);
    void finish(const std::string& job_id, const Bytes& image, const std::string& status_json);
    void abort(const std::string& job_id);
    void remove_completed(const std::string& job_id, const std::string& user);
    Bytes status(const std::string& job_id) const;
    Bytes download(const std::string& job_id) const;
    Bytes source(const std::string& job_id) const;
    Bytes tile(const std::string& job_id, unsigned tile_id) const;
    std::string owner(const std::string& job_id) const;
    std::vector<std::pair<std::string, std::string>> completed_jobs(const std::string& user) const;
    const InodeFs& filesystem() const { return disk_; }
#ifdef OS_EXTENSIONS
    os_ext::Recovery& recovery() { return recovery_; }
#endif

private:
    std::string job_path(const std::string& job_id) const;
    mutable std::mutex mutex_;
    InodeFs disk_;
    std::int64_t last_job_stamp_ = 0;
#ifdef OS_EXTENSIONS
    os_ext::Recovery recovery_;
#endif
};
