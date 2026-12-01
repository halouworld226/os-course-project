#include "checkpoint.hpp"
#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstdlib>
#include <sstream>
#include <stdexcept>

namespace os_ext {
namespace {
std::string path(const std::string& id) { return "/jobs/" + id; }
Bytes bytes(const std::string& text) { return Bytes(text.begin(), text.end()); }
std::string text(const Bytes& data) { return std::string(data.begin(), data.end()); }
unsigned number(const std::string& event, const std::string& key) {
    const auto marker = "\"" + key + "\":";
    const auto begin = event.find(marker);
    if (begin == std::string::npos) throw std::runtime_error("invalid checkpoint event");
    const auto first = event.data() + begin + marker.size();
    unsigned value = 0;
    const auto parsed = std::from_chars(first, event.data() + event.size(), value);
    if (parsed.ec != std::errc{} || parsed.ptr == first ||
        (parsed.ptr != event.data() + event.size() && *parsed.ptr != ',' && *parsed.ptr != '}'))
        throw std::runtime_error("invalid checkpoint event number");
    return value;
}
bool kind(const std::string& event, const char* name) {
    return event.find(std::string("\"event\":\"") + name + "\"") != std::string::npos;
}
bool enabled_setting() {
    const auto value = std::getenv("OS_RECOVERY");
    if (!value || std::string(value) == "1") return true;
    if (std::string(value) == "0") return false;
    throw std::runtime_error("OS_RECOVERY must be 0 or 1");
}
}

Recovery::Recovery(InodeFs& disk) : disk_(disk), enabled_(enabled_setting()) {
    if (enabled_) disk_.mkdir("/extensions");
}

void Recovery::save(const std::string& id, const ResumeState& state) {
    std::ostringstream out;
    out << "OSCHK1\n" << state.attempts.size() << '\n';
    for (const auto attempt : state.attempts) out << attempt << ' ';
    out << '\n';
    for (const auto& event : state.events) out << event << '\n';
    disk_.write(path(id) + "/checkpoint.txt", bytes(out.str()));
}

void Recovery::prepare(const std::string& id, Operation operation, bool high, unsigned tiles) {
    if (!enabled_) return;
    std::lock_guard<std::mutex> lock(mutex_);
    if (!tiles || tiles > 1024) throw std::runtime_error("invalid recovery tile count");
    std::uint64_t order = 0;
    if (disk_.exists("/extensions/sequence")) {
        const auto value = text(disk_.read("/extensions/sequence"));
        const auto result = std::from_chars(value.data(), value.data() + value.size(), order);
        if (result.ec != std::errc{} || result.ptr != value.data() + value.size())
            throw std::runtime_error("invalid recovery admission sequence");
    }
    if (++order == 0) throw std::runtime_error("recovery admission sequence exhausted");
    disk_.write("/extensions/sequence", bytes(std::to_string(order)));
    ResumeState state;
    state.attempts.resize(tiles);
    save(id, state);
    std::ostringstream ready;
    ready << "OSREC1\n" << static_cast<unsigned>(operation) << ' ' << high << ' ' << tiles << ' ' << order << '\n';
    // Last write marks a complete input/owner/checkpoint descriptor as recoverable.
    disk_.write(path(id) + "/ready.txt", bytes(ready.str()));
    live_[id] = std::move(state);
}

void Recovery::record(const std::string& id, const std::string& event) {
    if (!enabled_) return;
    std::lock_guard<std::mutex> lock(mutex_);
    auto& state = live_.at(id);
    const auto tile = number(event, "tile_id");
    const auto attempt = number(event, "attempt_id");
    if (tile >= state.attempts.size() || attempt == 0 || attempt > 3)
        throw std::runtime_error("invalid recovery attempt");
    if (kind(event, "tile_dispatched")) state.attempts[tile] = attempt;
    state.events.push_back(event);
    // Dispatch events are flushed before Worker::process is invoked.
    save(id, state);
}

void Recovery::forget(const std::string& id) {
    std::lock_guard<std::mutex> lock(mutex_);
    live_.erase(id);
}

std::vector<RecoveredJob> Recovery::scan() {
    std::vector<RecoveredJob> jobs;
    if (!enabled_) return jobs;
    std::lock_guard<std::mutex> lock(mutex_);
    for (const auto& id : disk_.list("/jobs")) {
        if (id.empty() || id.size() > 40 || id.find_first_not_of("0123456789-") != std::string::npos)
            throw std::runtime_error("invalid stored recovery job ID");
        const auto root = path(id);
        if (disk_.exists(root + "/status.json")) continue;
        // Unmarked (including legacy) incomplete records were never acknowledged
        // by this extension. Preserve them for inspection, do not guess parameters.
        if (!disk_.exists(root + "/ready.txt")) continue;
        RecoveredJob job;
        job.id = id;
        std::istringstream ready(text(disk_.read(root + "/ready.txt")));
        std::string magic, extra;
        unsigned operation = 0, high = 0, count = 0;
        if (!(ready >> magic >> operation >> high >> count >> job.order) || magic != "OSREC1" ||
            (operation != 1 && operation != 2) || high > 1 || !count || count > 1024 || !job.order || (ready >> extra))
            throw std::runtime_error("invalid recovery descriptor: " + id);
        job.operation = static_cast<Operation>(operation);
        job.high = high != 0;
        job.owner = text(disk_.read(root + "/owner.txt"));
        if (job.owner != "alice" && job.owner != "bob" && job.owner != "admin")
            throw std::runtime_error("invalid recovery owner");
        job.source = disk_.read(root + "/source.ppm");
        const auto image = decode_ppm(job.source);
        const auto tiles = partition(image);
        if (tiles.size() != count) throw std::runtime_error("recovery geometry mismatch");
        std::istringstream checkpoint(text(disk_.read(root + "/checkpoint.txt")));
        unsigned saved_count = 0;
        if (!(checkpoint >> magic >> saved_count) || magic != "OSCHK1" || saved_count != count)
            throw std::runtime_error("invalid recovery checkpoint");
        job.resume.attempts.resize(count);
        job.resume.pixels.resize(count);
        for (auto& attempt : job.resume.attempts) {
            if (!(checkpoint >> attempt) || attempt > 3) throw std::runtime_error("invalid saved attempts");
        }
        std::getline(checkpoint, extra);
        if (extra.find_first_not_of(" \r\t") != std::string::npos) throw std::runtime_error("invalid checkpoint header");
        std::vector<bool> committed(count, false);
        std::vector<unsigned> last_pid(count, 0);
        while (std::getline(checkpoint, extra)) {
            if (extra.empty()) continue;
            if (extra.find("\"job_id\":\"" + id + "\"") == std::string::npos ||
                !(kind(extra, "tile_dispatched") || kind(extra, "worker_exit") ||
                  kind(extra, "tile_requeued") || kind(extra, "tile_committed")))
                throw std::runtime_error("invalid saved event identity or type");
            const auto tile = number(extra, "tile_id");
            const auto attempt = number(extra, "attempt_id");
            if (tile >= count || !attempt || attempt > job.resume.attempts[tile])
                throw std::runtime_error("invalid saved event");
            const auto& geometry = tiles[tile];
            if (number(extra, "x") != geometry.x || number(extra, "y") != geometry.y ||
                number(extra, "width") != geometry.width || number(extra, "height") != geometry.height)
                throw std::runtime_error("invalid saved event geometry");
            if (kind(extra, "tile_dispatched")) last_pid[tile] = number(extra, "worker_pid");
            if (kind(extra, "tile_committed")) {
                if (committed[tile]) throw std::runtime_error("duplicate saved tile commit");
                committed[tile] = true;
            }
            job.resume.events.push_back(extra);
        }
        for (const auto& tile : tiles) {
            const auto tile_path = root + "/tiles/" + std::to_string(tile.id) + ".rgb";
            if (!disk_.exists(tile_path)) {
                if (committed[tile.id]) throw std::runtime_error("committed recovery tile missing");
                continue;
            }
            auto pixels = disk_.read(tile_path);
            if (pixels.size() != static_cast<std::size_t>(tile.width) * tile.height * 3 || !job.resume.attempts[tile.id])
                throw std::runtime_error("invalid saved tile");
            job.resume.pixels[tile.id] = std::move(pixels);
            if (!committed[tile.id]) {
                // Crash after tile file commit but before checkpoint event commit.
                // Preserve its last real PID/attempt; timestamp is recovery time.
                const auto now = std::chrono::duration_cast<std::chrono::milliseconds>(
                    std::chrono::system_clock::now().time_since_epoch()).count();
                std::ostringstream event;
                event << "{\"event\":\"tile_committed\",\"job_id\":\"" << id
                      << "\",\"tile_id\":" << tile.id << ",\"attempt_id\":" << job.resume.attempts[tile.id]
                      << ",\"worker_pid\":" << last_pid[tile.id] << ",\"timestamp_ms\":" << now
                      << ",\"x\":" << tile.x << ",\"y\":" << tile.y << ",\"width\":" << tile.width
                      << ",\"height\":" << tile.height << ",\"priority\":\"" << (job.high ? "high" : "normal")
                      << "\",\"recovered\":true}";
                job.resume.events.push_back(event.str());
            }
        }
        // Reading a recoverable image must not require additional free space.
        // Synthesized commit events are included in the next checkpoint or final
        // status; if startup itself is interrupted they are reconstructed again.
        live_[id] = job.resume;
        jobs.push_back(std::move(job));
        if (jobs.size() > 8) throw std::runtime_error("too many recoverable jobs");
    }
    std::sort(jobs.begin(), jobs.end(), [](const auto& a, const auto& b) { return a.order < b.order; });
    return jobs;
}
}
