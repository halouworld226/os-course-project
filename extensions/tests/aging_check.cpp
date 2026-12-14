#include "../scheduling/policy_queue.hpp"
#include <iostream>
#include <stdexcept>
#include <memory>
struct FakeClock {
    using time_point = std::chrono::steady_clock::time_point;
    inline static time_point current{};
    static time_point now() { return current; }
    static void at(unsigned ms) { current = time_point{} + std::chrono::milliseconds(ms); }
};
struct Job { std::string id; bool high; };
struct Task { std::shared_ptr<Job> job; unsigned tile; };
using Queue = os_ext::PolicyQueue<Task, FakeClock>;
using Policy = os_ext::SchedulingPolicy;
void check(bool ok, const char* why) { if (!ok) throw std::runtime_error(why); }
void add(Queue& q, const char* id, unsigned tile = 0, bool high = false) {
    q.push({std::make_shared<Job>(Job{id, high}), tile}, high);
}
void expect(Queue& q, const char* id, unsigned tile = 0) {
    auto t = q.pop();
    if (t.job->id != id || t.tile != tile)
        throw std::runtime_error(std::string("expected ") + id + ":" + std::to_string(tile) +
                                 ", got " + t.job->id + ":" + std::to_string(t.tile));
}
int main() {
    try {
        const auto normal = os_ext::TilePriority::from_image(false);
        const auto high = os_ext::TilePriority::from_image(true);
        check(normal.initial == 0 && high.initial == 4, "image-to-tile initial values");
        for (unsigned ms = 0; ms <= 1250; ++ms) {
            check(normal.effective(std::chrono::milliseconds(ms), 250) == ms / 250, "normal +1 step");
            check(high.effective(std::chrono::milliseconds(ms), 250) == 4 + ms / 250, "high +1 step");
        }
        check(normal.effective(std::chrono::milliseconds::max(), 1) == 255, "large wait overflow");
        check(os_ext::parse_aging_ms("") == 250, "default step");
        // One increment does not jump directly to the high class: 1 < 4.
        FakeClock::at(0); Queue gradual(Policy::Aging, 250); add(gradual, "N");
        FakeClock::at(250); add(gradual, "H", 0, true); expect(gradual, "H");
        FakeClock::at(999); add(gradual, "H", 1, true); expect(gradual, "H", 1);
        FakeClock::at(1000); add(gradual, "H", 2, true); expect(gradual, "N"); expect(gradual, "H", 2);
        // Global FIFO for ties; there is no compulsory H/N alternation.
        FakeClock::at(0); Queue batch(Policy::Aging, 250); add(batch, "N", 0); add(batch, "N", 1);
        FakeClock::at(1000); add(batch, "H", 0, true); add(batch, "H", 1, true);
        expect(batch, "N", 0); expect(batch, "N", 1); expect(batch, "H", 0); expect(batch, "H", 1);
        // High tiles age too, so old high work still outranks old normal work.
        FakeClock::at(0); Queue both(Policy::Aging, 250); add(both, "N"); add(both, "H", 0, true);
        FakeClock::at(1000); expect(both, "H"); expect(both, "N");
        FakeClock::at(0); Queue overtake(Policy::Aging, 250); add(overtake, "N");
        FakeClock::at(1250); add(overtake, "H", 0, true); auto running = overtake.pop();
        check(running.job->id == "N" && !running.job->high, "aging changed image priority");
        // Retry begins a new waiting episode, excluding previous running time.
        overtake.push(running, false); expect(overtake, "H");
        FakeClock::at(2249); add(overtake, "H", 1, true); expect(overtake, "H", 1);
        FakeClock::at(2250); add(overtake, "H", 2, true); expect(overtake, "N"); expect(overtake, "H", 2);
        // Saturation must not wrap; global FIFO breaks cross-class cap ties.
        FakeClock::at(0); Queue cap(Policy::Aging, 1); add(cap, "N");
        FakeClock::at(1); add(cap, "H", 0, true);
        FakeClock::at(1000000); expect(cap, "N"); expect(cap, "H");
        // Continuing fresh high arrivals: N is served after four increments.
        FakeClock::at(0); Queue strict(Policy::Priority, 250), aging(Policy::Aging, 250);
        add(strict, "N"); add(aging, "N"); bool served = false;
        for (unsigned i = 1; i <= 100; ++i) {
            FakeClock::at(i * 250); add(strict, "H", i, true); expect(strict, "H", i);
            add(aging, "H", i, true); auto tile = aging.pop();
            if (tile.job->id == "N") { check(i == 4, "wrong overtaking time"); served = true; }
        }
        check(served && strict.normal_queue().size() == 1, "sustained-arrival comparison failed");
        FakeClock::at(0); Queue cancel(Policy::Aging, 250);
        add(cancel, "cancel"); add(cancel, "cancel", 1, true); add(cancel, "N");
        cancel.remove_job("cancel"); cancel.remove_job("absent");
        FakeClock::at(1000); add(cancel, "H", 0, true); expect(cancel, "N"); expect(cancel, "H");
        bool rejected = false;
        try { cancel.pop(); } catch (const std::out_of_range&) { rejected = true; }
        check(rejected, "empty pop accepted"); add(cancel, "reuse"); expect(cancel, "reuse");
        for (const auto& value : {"0", "-1", "+1", "600001", "x", "1x", " 1", "1 ", "1.5", "4294967296"}) {
            rejected = false;
            try { os_ext::parse_aging_ms(value); } catch (const std::invalid_argument&) { rejected = true; }
            check(rejected, "invalid interval accepted");
        }
        for (unsigned value : {0u, 600001u}) {
            rejected = false;
            try { Queue invalid(Policy::Aging, value); } catch (const std::invalid_argument&) { rejected = true; }
            check(rejected, "invalid constructor interval");
        }
        std::cout << "PASS gradual aging, both-class aging, FIFO ties, saturation, image separation, retry, cancellation\n";
    } catch (const std::exception& e) { std::cerr << "FAIL aging selection: " << e.what() << '\n'; return 1; }
}
