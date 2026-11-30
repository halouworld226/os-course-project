#include "net.hpp"

#include <iostream>
#include <stdexcept>

class ReplyStream final : public RequestStream {
public:
    explicit ReplyStream(bool disconnect) : disconnect_(disconnect) {}
    std::string bytes;
private:
    bool disconnect_;
    std::size_t read(std::uint8_t*, std::size_t) override { return 0; }
    std::size_t write(const std::uint8_t* data, std::size_t size) override {
        if (disconnect_) throw std::runtime_error("peer reset while server was overloaded");
        bytes.append(reinterpret_cast<const char*>(data), size);
        return size;
    }
};

int main() {
    ReplyStream gone(true), available(false);
    if (reject_overloaded(gone)) throw std::runtime_error("disconnect reported as a successful reply");
    if (!reject_overloaded(available) || available.bytes.rfind("ERR\n", 0) != 0) {
        throw std::runtime_error("overload response missing after previous client disconnect");
    }
    std::cout << "PASS: overload peer reset is isolated and subsequent rejection reply succeeds\n";
}
