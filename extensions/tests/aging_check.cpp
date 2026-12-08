#include "../scheduling/policy_queue.hpp"
#include <iostream>
#include <stdexcept>
#include <memory>
#include <vector>

struct FakeClock {
    using time_point = std::chrono::steady_clock::time_point;
    inline static time_point current{};
    static time_point now() { return current; }
    static void at(unsigned ms) { current = time_point{} + std::chrono::milliseconds(ms); }
};
struct Job { std::string id; };
struct Task { std::shared_ptr<Job> job; unsigned tile; };
using Queue = os_ext::PolicyQueue<Task, FakeClock>;
using Policy = os_ext::SchedulingPolicy;
void check(bool ok, const char* why) { if (!ok) throw std::runtime_error(why); }
void add(Queue& q, const char* id, unsigned tile = 0, bool high = false) {
    q.push({std::make_shared<Job>(Job{id}), tile}, high);
}
void expect(Queue& q, const char* id, unsigned tile = 0) {
    auto t = q.pop();
    check(t.job->id == id && t.tile == tile, "wrong dispatch order");
}

int main() {
    try {
        os_ext::parse_scheduling_policy("aging");
        FakeClock::at(0);
        Queue q(Policy::Aging, 1000);
        add(q, "N", 0); add(q, "N", 1); add(q, "H", 0, true); add(q, "H", 1, true);
        FakeClock::at(999); expect(q, "H", 0);
        FakeClock::at(1000); expect(q, "N", 0); // exact >= boundary
        add(q, "H", 2, true);
        expect(q, "H", 1); expect(q, "N", 1); expect(q, "H", 2);
        check(q.empty(), "queue did not drain");

        // Negative control: with a high arrival before each pop, priority
        // never serves the waiting normal task. The same invariant extends
        // inductively if arrivals continue forever (not a runtime experiment).
        FakeClock::at(0); Queue strict(Policy::Priority, 1);
        Queue progressing(Policy::Aging, 1);
        add(strict, "N"); add(progressing, "N");
        for (unsigned i = 0; i < 1000; ++i) {
            FakeClock::at(i + 1);
            add(strict, "H", i, true); expect(strict, "H", i);
        }
        check(strict.normal_queue().size() == 1, "priority negative control lost low task");
        add(progressing, "H", 0, true); expect(progressing, "N"); expect(progressing, "H");
        expect(strict, "N");

        // Fresh time and FIFO position on retry; waiting does not accumulate
        // across attempts. The already-popped tile remains nonpreemptive.
        FakeClock::at(0); Queue retry(Policy::Aging, 1000);
        add(retry, "N"); add(retry, "H", 0, true);
        FakeClock::at(1000); auto running = retry.pop();
        retry.push(running, false); add(retry, "H", 1, true);
        expect(retry, "H", 0);
        FakeClock::at(1999); expect(retry, "H", 1);
        add(retry, "H", 2, true); FakeClock::at(2000); expect(retry, "N");
        check(running.job->id == "N", "running task changed"); expect(retry, "H", 2);

        // Thousands of expired normal tasks cannot starve high work; both
        // priority queues keep FIFO and receive alternating opportunities.
        FakeClock::at(0); Queue flood(Policy::Aging, 1);
        for (unsigned i = 0; i < 1000; ++i) { add(flood, "N", i); add(flood, "H", i, true); }
        FakeClock::at(1);
        for (unsigned i = 0; i < 1000; ++i) { expect(flood, "N", i); expect(flood, "H", i); }

        FakeClock::at(0); Queue cancel(Policy::Aging, 1000);
        add(cancel, "cancel", 0); add(cancel, "cancel", 1, true);
        FakeClock::at(500); add(cancel, "N"); add(cancel, "H", 0, true);
        cancel.remove_job("cancel"); cancel.remove_job("absent");
        check(cancel.size() == 2 && cancel.high_queue().size() == 1 && cancel.normal_queue().size() == 1,
              "cancellation left tasks");
        FakeClock::at(1000); expect(cancel, "H");
        add(cancel, "H", 1, true); FakeClock::at(1500); expect(cancel, "N"); expect(cancel, "H", 1);
        add(cancel, "cancel"); cancel.remove_job("cancel");
        bool empty_rejected = false;
        try { cancel.pop(); } catch (const std::out_of_range&) { empty_rejected = true; }
        check(empty_rejected, "empty pop accepted");
        add(cancel, "reuse"); expect(cancel, "reuse");

        for (const auto& value : {"0", "-1", "+1", "600001", "x", "1x", " 1", "1 ", "1.5", "4294967296"}) {
            bool rejected = false;
            try { os_ext::parse_aging_ms(value); } catch (const std::invalid_argument&) { rejected = true; }
            check(rejected, "invalid threshold accepted");
        }
        check(os_ext::parse_aging_ms("") == 1000 && os_ext::parse_aging_ms("1") == 1 &&
              os_ext::parse_aging_ms("600000") == 600000, "threshold defaults/bounds");
        for (unsigned value : {0u, 600001u}) {
            bool rejected = false;
            try { Queue invalid(Policy::Aging, value); } catch (const std::invalid_argument&) { rejected = true; }
            check(rejected, "constructor accepted invalid threshold");
        }
        check(q.policy() == Policy::Aging && q.aging_ms() == 1000 &&
              std::string(os_ext::scheduling_policy_name(q.policy())) == "aging", "actual config");
        std::cout << "PASS aging boundary, FIFO, retry reset, cancellation, two-class progress, configuration\n";
    } catch (const std::exception& e) {
        std::cerr << "FAIL aging selection: " << e.what() << '\n';
        return 1;
    }
}
