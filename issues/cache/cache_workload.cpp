// Real InodeFs cache benchmark. Default build does not flush OS caches.
#include "inode_fs.hpp"

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
#ifdef CACHE_PAGE_CONTROL
#include "cache_page_control.hpp"
#endif
#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace {
using Clock = std::chrono::steady_clock;
struct File { std::string path; Bytes bytes; };

// This MinGW runtime's steady_clock can be too coarse for small file reads.
// QueryPerformanceCounter supplies the monotonic high-resolution Windows timer.
double now_seconds() {
#ifdef _WIN32
    LARGE_INTEGER value, frequency;
    if (!QueryPerformanceCounter(&value) || !QueryPerformanceFrequency(&frequency))
        throw std::runtime_error("high resolution timer unavailable");
    return static_cast<double>(value.QuadPart) / static_cast<double>(frequency.QuadPart);
#else
    return std::chrono::duration<double>(Clock::now().time_since_epoch()).count();
#endif
}

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}

// Deterministic valid binary PPM. Offsets produce real crops of the same source.
Bytes ppm(unsigned edge, unsigned seed, unsigned offset_x = 0, unsigned offset_y = 0) {
    const auto header = "P6\n" + std::to_string(edge) + " " + std::to_string(edge) + "\n255\n";
    Bytes result(header.begin(), header.end());
    result.reserve(result.size() + 3ULL * edge * edge);
    for (unsigned y = offset_y; y < offset_y + edge; ++y)
        for (unsigned x = offset_x; x < offset_x + edge; ++x)
            for (unsigned channel = 0; channel < 3; ++channel)
                result.push_back(static_cast<std::uint8_t>((x * 17 + y * 31 + channel * 67 + seed * 43) ^ (x * y + seed)));
    return result;
}

std::string hash(const Bytes& bytes) {
    std::uint64_t value = 14695981039346656037ULL;
    for (auto byte : bytes) { value ^= byte; value *= 1099511628211ULL; }
    std::ostringstream output;
    output << std::hex << std::setfill('0') << std::setw(16) << value;
    return output.str();
}

void phase(InodeFs& fs, const std::vector<File>& files, const std::string& scenario,
           const std::string& name, unsigned rounds) {
    // Retain outputs so exact equality checks and hash work occur outside timing.
    // This also makes all reads observable. Allocation/copy inside fs.read IS timed.
    std::vector<Bytes> outputs;
    outputs.reserve(files.size() * rounds);
    const auto before = fs.cache_statistics();
#ifdef CACHE_PAGE_CONTROL
    page_control::controller->begin_phase();
    double elapsed = 0;
    for (unsigned round = 0; round < rounds; ++round)
        for (const auto& file : files) {
            page_control::controller->before_read();
            const auto start = now_seconds();
            outputs.push_back(fs.read(file.path));
            elapsed += now_seconds() - start;
            page_control::controller->after_read();
        }
#else
    const auto start = now_seconds();
    for (unsigned round = 0; round < rounds; ++round)
        for (const auto& file : files) outputs.push_back(fs.read(file.path));
    const auto finish = now_seconds();
    const auto elapsed = finish - start;
#endif
    const auto after = fs.cache_statistics();
    std::uint64_t bytes_read = 0;
    for (std::size_t i = 0; i < outputs.size(); ++i) {
        require(outputs[i] == files[i % files.size()].bytes, "byte mismatch: " + files[i % files.size()].path);
        bytes_read += outputs[i].size();
    }
    require(after.entries <= after.capacity, "cache capacity exceeded");
    std::cout << std::setprecision(12)
              << "{\"scenario\":\"" << scenario << "\",\"phase\":\"" << name
              << "\",\"capacity_blocks\":" << after.capacity
              << ",\"payload_budget_bytes\":" << after.capacity * 4096ULL
              << ",\"elapsed_ms\":" << elapsed * 1000.0
              << ",\"read_operations\":" << outputs.size() << ",\"bytes_read\":" << bytes_read
              << ",\"retained_output_bytes\":" << bytes_read
              << ",\"hits\":" << after.hits - before.hits
              << ",\"misses\":" << after.misses - before.misses
              << ",\"disk_reads\":" << after.disk_reads - before.disk_reads
              << ",\"evictions\":" << after.evictions - before.evictions
              << ",\"invalidations\":" << after.invalidations - before.invalidations
              << ",\"entries_before\":" << before.entries << ",\"entries_after\":" << after.entries
              << ",\"resident_payload_bytes\":" << after.entries * 4096ULL
              << ",\"byte_equality_verified\":true,\"files\":[";
    for (std::size_t i = 0; i < files.size(); ++i) {
        if (i) std::cout << ',';
        std::cout << "{\"path\":\"" << files[i].path << "\",\"bytes\":" << files[i].bytes.size()
                  << ",\"data_blocks\":" << (files[i].bytes.size() + 4091) / 4092
                  << ",\"fnv1a64\":\"" << hash(outputs[i]) << "\"}";
    }
    std::cout << ']';
#ifdef CACHE_PAGE_CONTROL
    page_control::controller->write_json(std::cout);
#endif
    std::cout << "}\n";
}
}

int main(int argc, char** argv) {
    try {
        require(argc == 4 || argc == 5,
                "usage: cache_workload NEW_DIRECTORY CAPACITY whole65|whole512|whole2048|hotspot64|fullscan2048 [--smoke]");
        const std::filesystem::path directory(argv[1]);
        require(!std::filesystem::exists(directory), "output directory must not already exist");
        const std::string capacity = argv[2], scenario = argv[3];
        require(capacity == "0" || capacity == "256" || capacity == "4096" || capacity == "16384", "unsupported comparison capacity");
        const bool smoke = argc == 5;
        require(!smoke || std::string(argv[4]) == "--smoke", "unknown flag");
#ifdef _WIN32
        _putenv_s("OS_CACHE_BLOCKS", capacity.c_str());
#else
        setenv("OS_CACHE_BLOCKS", capacity.c_str(), 1);
#endif
        std::vector<File> files;
        unsigned rounds = 0;
        if (scenario == "whole65" || scenario == "whole512" || scenario == "whole2048") {
            const auto edge = static_cast<unsigned>(std::stoul(scenario.substr(5)));
            files.push_back({"/image.ppm", ppm(edge, 7)});
            rounds = edge == 65 ? 400 : edge == 512 ? 40 : 6;
        } else if (scenario == "hotspot64") {
            for (unsigned i = 0; i < 16; ++i)
                files.push_back({"/preview-" + std::to_string(i) + ".ppm", ppm(64, 7, (i % 4) * 64, (i / 4) * 64)});
            rounds = 64;
        } else if (scenario == "fullscan2048") {
            for (unsigned i = 0; i < 3; ++i)
                files.push_back({"/image-" + std::to_string(i) + ".ppm", ppm(2048, 7 + i)});
            rounds = 3;
        } else throw std::runtime_error("unknown scenario");
        if (smoke) rounds = 1;
        std::filesystem::create_directories(directory);
        const auto image = directory / "disk.img";
        {
            InodeFs provision(image, 64ULL * 1024 * 1024);
            if (scenario == "hotspot64") provision.write("/source.ppm", ppm(2048, 7));
            for (const auto& file : files) provision.write(file.path, file.bytes);
        }
        {
            // Fresh application cache, but intentionally warm/unknown OS filesystem cache.
            InodeFs fs(image);
            require(fs.cache_statistics().entries == 0, "reopen must start with empty application cache");
            require(fs.cache_statistics().capacity == std::stoul(capacity), "compile with OS_EXTENSIONS");
#ifdef CACHE_PAGE_CONTROL
            page_control::controller = std::make_unique<page_control::Controller>(image);
#endif
            phase(fs, files, scenario, "first_read", 1);
            phase(fs, files, scenario, "repeated_read", rounds);
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL " << error.what() << '\n';
        return 1;
    }
}
