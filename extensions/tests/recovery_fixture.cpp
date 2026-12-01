// Construct exact interruption boundaries using real image/checkpoint writes.
// Kept out of production: no runtime crash switches are required in the server.
#include "../../src/inode_fs.hpp"
#include "../../extensions/recovery/checkpoint.hpp"
#include <iostream>
#include <sstream>
#include <stdexcept>

Bytes bytes(const std::string& value) { return Bytes(value.begin(), value.end()); }

int main(int argc, char** argv) {
    try {
        if (argc != 3) throw std::runtime_error("usage: recovery_fixture DATA MODE");
        const std::string mode = argv[2], id = "1000-0", root = "/jobs/" + id;
        const bool pressure = mode == "full_scan" || mode == "final_image_full";
        InodeFs disk(std::filesystem::path(argv[1]) / "disk.img", pressure ? 4ULL * 1024 * 1024 : 128ULL * 1024 * 1024);
        disk.mkdir("/jobs");
        disk.mkdir(root);
        disk.mkdir(root + "/tiles");
        Image source{65, 65, Bytes(65 * 65 * 3)};
        for (std::size_t i = 0; i < source.pixels.size(); ++i) source.pixels[i] = static_cast<std::uint8_t>(i * 17);
        disk.write(root + "/source.ppm", encode_ppm(source));
        disk.write(root + "/job.json", bytes("{\"operation\":\"invert\",\"priority\":\"high\",\"width\":65,\"height\":65,\"tile_total\":4}"));
        disk.write(root + "/owner.txt", bytes("alice"));
        if (mode == "full_scan") {
            disk.mkdir("/jobs/999-0");
            disk.write("/jobs/999-0/owner.txt", bytes("bob"));
            disk.write("/jobs/999-0/result.ppm", encode_ppm(source));
            disk.write("/jobs/999-0/status.json", bytes("{\"state\":\"complete\"}"));
        }
        os_ext::Recovery recovery(disk);
        const auto tiles = partition(source);
        if (mode == "unaccepted") return 0;
        recovery.prepare(id, Operation::invert, true, static_cast<unsigned>(tiles.size()));
        if (mode == "corrupt") {
            disk.write(root + "/checkpoint.txt", bytes("corrupt"));
            return 0;
        }
        if (mode == "prepared") return 0;
        auto event = [&](const Tile& tile, const char* name, unsigned attempt) {
            std::ostringstream out;
            out << "{\"event\":\"" << name << "\",\"job_id\":\"" << id << "\",\"tile_id\":" << tile.id
                << ",\"attempt_id\":" << attempt << ",\"worker_pid\":100,\"timestamp_ms\":1000,\"x\":" << tile.x
                << ",\"y\":" << tile.y << ",\"width\":" << tile.width << ",\"height\":" << tile.height
                << ",\"priority\":\"high\"}";
            recovery.record(id, out.str());
        };
        if (mode == "exhausted") {
            for (unsigned attempt = 1; attempt <= 3; ++attempt) event(tiles[0], "tile_dispatched", attempt);
            return 0;
        }
        Image result{source.width, source.height, Bytes(source.pixels.size())};
        for (const auto& tile : tiles) {
            auto pixels = extract_tile(source, tile);
            process_pixels(Operation::invert, pixels);
            event(tile, "tile_dispatched", 1);
            disk.write(root + "/tiles/" + std::to_string(tile.id) + ".rgb", pixels);
            if (mode != "missing_commit") event(tile, "tile_committed", 1);
            place_tile(result, tile, pixels);
        }
        if (mode == "final_image" || pressure) disk.write(root + "/result.ppm", encode_ppm(result));
        else if (mode != "all_tiles" && mode != "missing_commit" && mode != "unknown_event" && mode != "wrong_job")
            throw std::runtime_error("unknown mode");
        if (mode == "unknown_event" || mode == "wrong_job") {
            const auto data = disk.read(root + "/checkpoint.txt");
            std::string checkpoint(data.begin(), data.end());
            const std::string from = mode == "unknown_event" ? "tile_dispatched" : "1000-0";
            checkpoint.replace(checkpoint.find(from), from.size(), mode == "unknown_event" ? "alien_event" : "1001-0");
            disk.write(root + "/checkpoint.txt", bytes(checkpoint));
        }
        if (pressure) {
            const auto reserve = mode == "full_scan" ? 0u : 1u;
            const auto free = disk.statistics().free_blocks;
            disk.write("/filler", Bytes(static_cast<std::size_t>(free - reserve) * 4092, 42));
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
