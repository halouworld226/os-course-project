// Linux-only experimental instrumentation. Never linked into the server.
#pragma once
#ifndef __linux__
#error CACHE_PAGE_CONTROL requires Linux
#endif
#include <algorithm>
#include <cerrno>
#include <cstring>
#include <fstream>
#include <limits>
#include <memory>
#include <sys/mman.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>

namespace page_control {
class Controller {
    int fd_ = -1;
    void* map_ = MAP_FAILED;
    std::size_t size_ = 0;
    std::vector<unsigned char> residency_;
    std::string mode_;
    std::uint64_t reads_ = 0, drops_ = 0, io_before_ = 0, io_bytes_ = 0;
    std::uint64_t resident_min_ = 0, resident_max_ = 0, pre_drop_max_ = 0;
    double drop_ms_ = 0;

    static void check(bool ok, const char* what) {
        if (!ok) throw std::runtime_error(std::string(what) + ": " + std::strerror(errno));
    }
    std::uint64_t resident_pages() {
        check(mincore(map_, size_, residency_.data()) == 0, "mincore");
        return std::count_if(residency_.begin(), residency_.end(), [](unsigned char p) { return p & 1; });
    }
    static std::uint64_t read_bytes() {
        std::ifstream input("/proc/self/io");
        std::string key;
        std::uint64_t value;
        while (input >> key >> value) if (key == "read_bytes:") return value;
        throw std::runtime_error("read_bytes missing from /proc/self/io");
    }
public:
    explicit Controller(const std::filesystem::path& image) {
        const auto* mode = std::getenv("OS_BENCH_PAGE_CACHE");
        mode_ = mode ? mode : "normal";
        if (mode_ != "normal" && mode_ != "cold_start" && mode_ != "cold_each_read")
            throw std::runtime_error("unknown OS_BENCH_PAGE_CACHE mode");
        fd_ = open(image.c_str(), O_RDONLY | O_CLOEXEC);
        check(fd_ >= 0, "open image for residency checks");
        struct stat info{};
        check(fstat(fd_, &info) == 0, "fstat image");
        size_ = static_cast<std::size_t>(info.st_size);
        const auto page = static_cast<std::size_t>(sysconf(_SC_PAGESIZE));
        residency_.resize((size_ + page - 1) / page);
        // Map without touching any bytes; mincore observes residency without warming it.
        map_ = mmap(nullptr, size_, PROT_READ, MAP_SHARED, fd_, 0);
        check(map_ != MAP_FAILED, "mmap image");
        // Provisioning is complete. Flush dirty pages once, outside all timing,
        // so subsequent drop_caches writes can evict this image's clean pages.
        check(syncfs(fd_) == 0, "syncfs before measurements");
    }
    ~Controller() {
        if (map_ != MAP_FAILED) munmap(map_, size_);
        if (fd_ >= 0) close(fd_);
    }
    void begin_phase() {
        drops_ = io_bytes_ = pre_drop_max_ = resident_max_ = 0;
        resident_min_ = std::numeric_limits<std::uint64_t>::max();
        drop_ms_ = 0;
    }
    void before_read() {
        const bool drop = mode_ == "cold_each_read" || (mode_ == "cold_start" && reads_ == 0);
        if (drop) {
            pre_drop_max_ = std::max(pre_drop_max_, resident_pages());
            const auto start = std::chrono::steady_clock::now();
            const int command = open("/proc/sys/vm/drop_caches", O_WRONLY | O_CLOEXEC);
            check(command >= 0, "open drop_caches (requires privileged Linux container)");
            const auto written = write(command, "1\n", 2);
            const auto saved_errno = errno;
            close(command);
            errno = saved_errno;
            check(written == 2, "write drop_caches");
            drop_ms_ += std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
            ++drops_;
        }
        const auto resident = resident_pages();
        if (drop && resident != 0)
            throw std::runtime_error("drop_caches left " + std::to_string(resident) + " resident image pages");
        resident_min_ = std::min(resident_min_, resident);
        resident_max_ = std::max(resident_max_, resident);
        io_before_ = read_bytes();
    }
    void after_read() {
        io_bytes_ += read_bytes() - io_before_;
        ++reads_;
    }
    void write_json(std::ostream& output) const {
        output << ",\"page_cache_mode\":\"" << mode_ << "\""
               << ",\"drop_calls\":" << drops_ << ",\"drop_elapsed_ms_excluded\":" << drop_ms_
               << ",\"linux_read_bytes\":" << io_bytes_
               << ",\"image_pages\":" << residency_.size()
               << ",\"resident_pages_before_read_min\":" << resident_min_
               << ",\"resident_pages_before_read_max\":" << resident_max_
               << ",\"resident_pages_before_drop_max\":" << pre_drop_max_;
    }
};
inline std::unique_ptr<Controller> controller;
}
