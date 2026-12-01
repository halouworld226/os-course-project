#include "../scheduling/policy_queue.hpp"
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

struct Job { std::string id; bool high; };
struct Task { std::shared_ptr<Job> job; unsigned tile_id; };
using Queue = os_ext::PolicyQueue<Task>;
using Policy = os_ext::SchedulingPolicy;

void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
void add(Queue& queue, const char* id, unsigned tile, bool high = false) {
    queue.push({std::make_shared<Job>(Job{id, high}), tile}, high);
}
std::string label(const Task& task) { return task.job->id + std::to_string(task.tile_id); }
void order(Queue& queue, const std::vector<std::string>& expected) {
    for (const auto& value : expected) {
        check(!queue.empty(), "queue unexpectedly empty");
        const auto actual = label(queue.pop());
        if (actual != value) throw std::runtime_error("expected " + value + ", got " + actual);
    }
    check(queue.empty() && queue.size() == 0, "queue did not drain");
}
int main() {
    try {
        // A late high arrival must bypass queued normal tiles, but cannot
        // change the task already returned to a running worker.
        Queue priority;
        add(priority, "N", 0); add(priority, "N", 1);
        const auto running = priority.pop();
        add(priority, "H", 0, true); add(priority, "H", 1, true);
        check(label(running) == "N0", "running task changed at enqueue");
        priority.push(running, false);
        order(priority, {"H0", "H1", "N1", "N0"});

        // FIFO ignores priority and uses a fresh enqueue position for retry.
        Queue fifo(Policy::Fifo);
        add(fifo, "N", 0); add(fifo, "H", 0, true); add(fifo, "N", 1);
        const auto retry = fifo.pop();
        fifo.push(retry, false); add(fifo, "H", 1, true);
        order(fifo, {"H0", "N1", "N0", "H1"});

        // Equal clock timestamps cannot break FIFO: no wall clock is used.
        Queue interleave(Policy::Fifo);
        add(interleave, "H", 0, true); add(interleave, "N", 0);
        add(interleave, "H", 1, true); add(interleave, "N", 1);
        order(interleave, {"H0", "N0", "H1", "N1"});

        // RR rotates jobs, not priorities or individual queue fronts.
        Queue rr(Policy::RoundRobin);
        add(rr, "A", 0); add(rr, "A", 1); add(rr, "A", 2);
        add(rr, "B", 0, true); add(rr, "B", 1, true); add(rr, "C", 0);
        order(rr, {"A0", "B0", "C0", "A1", "B1", "A2"});
        add(rr, "A", 3); add(rr, "A", 4); add(rr, "B", 2, true);
        auto failed = rr.pop();
        add(rr, "C", 1); rr.push(failed, false);
        order(rr, {"B2", "A4", "C1", "A3"});

        // A permanently backlogged high job must not starve normal jobs in RR.
        Queue fair(Policy::RoundRobin);
        for (unsigned tile = 0; tile < 100; ++tile) add(fair, "H", tile, true);
        for (unsigned tile = 0; tile < 100; ++tile) add(fair, "N", tile);
        for (unsigned tile = 0; tile < 100; ++tile) {
            check(label(fair.pop()) == "H" + std::to_string(tile), "RR lost high job FIFO");
            check(label(fair.pop()) == "N" + std::to_string(tile), "RR starved normal job");
        }
        check(fair.empty(), "RR fairness fixture did not drain");

        // A job's own FIFO is independent of priority if the caller mixes it.
        Queue mixed(Policy::RoundRobin);
        add(mixed, "A", 0); add(mixed, "B", 0, true); add(mixed, "A", 1, true);
        order(mixed, {"A0", "B0", "A1"});

        for (auto policy : {Policy::Priority, Policy::Fifo, Policy::RoundRobin}) {
            Queue queue(policy);
            add(queue, "A", 0); add(queue, "B", 0, true);
            add(queue, "A", 1, true); add(queue, "C", 0);
            queue.remove_job("A"); queue.remove_job("missing");
            check(queue.high_queue().size() == 1 && queue.normal_queue().size() == 1,
                  "rollback left orphaned tasks");
            order(queue, {"B0", "C0"});
            bool rejected = false;
            try { queue.pop(); } catch (const std::out_of_range&) { rejected = true; }
            check(rejected, "empty pop was accepted");
            add(queue, "A", 2); order(queue, {"A2"});
        }
        check(os_ext::parse_scheduling_policy("") == Policy::Priority, "empty policy default");
        check(os_ext::parse_scheduling_policy("priority") == Policy::Priority, "priority parser");
        check(os_ext::parse_scheduling_policy("fifo") == Policy::Fifo, "fifo parser");
        check(os_ext::parse_scheduling_policy("round_robin") == Policy::RoundRobin, "RR parser");
        bool invalid = false;
        try { os_ext::parse_scheduling_policy("random"); }
        catch (const std::invalid_argument&) { invalid = true; }
        check(invalid, "invalid policy silently accepted");
        std::cout << "PASS policy orders: priority, global FIFO, round robin, retries, rollback, task boundaries\n";
    } catch (const std::exception& error) {
        std::cerr << "FAIL: " << error.what() << '\n';
        return 1;
    }
}
