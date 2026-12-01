#pragma once
#include "../../src/image.hpp"
#include <string>
#include <vector>

namespace os_ext {
struct ResumeState {
    std::vector<Bytes> pixels;
    std::vector<unsigned> attempts;
    std::vector<std::string> events;
};
struct RecoveredJob {
    std::string id;
    Bytes source;
    std::string owner;
    Operation operation = Operation::grayscale;
    bool high = false;
    std::uint64_t order = 0;
    ResumeState resume;
};
}
