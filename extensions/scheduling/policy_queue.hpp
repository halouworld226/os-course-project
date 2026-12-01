#pragma once
#include <deque>
#include <string>
#include <stdexcept>
#include <cstdlib>
#include <algorithm>
#include <cstdint>
#include <limits>
#include <list>
#include <type_traits>
#include <utility>
namespace os_ext {
enum class SchedulingPolicy { Priority, Fifo, RoundRobin };
inline SchedulingPolicy parse_scheduling_policy(const std::string& value) {
    if (value.empty() || value == "priority") return SchedulingPolicy::Priority;
    if (value == "fifo") return SchedulingPolicy::Fifo;
    if (value == "round_robin") return SchedulingPolicy::RoundRobin;
    throw std::invalid_argument("OS_SCHED_POLICY must be priority, fifo, or round_robin");
}
inline SchedulingPolicy scheduling_policy_from_env() {
    const auto* value = std::getenv("OS_SCHED_POLICY");
    return parse_scheduling_policy(value ? value : "");
}
// The caller serializes access. A pop selects one whole tile; running work is
// never represented here, so arrivals cannot preempt an executing tile.
// Job IDs must remain immutable and uniquely identify scheduler jobs.
template<class Task> class PolicyQueue {
    static_assert(std::is_nothrow_move_constructible<Task>::value &&
                  std::is_nothrow_move_assignable<Task>::value,
                  "policy tasks must support nonthrowing moves");
    std::deque<Task> high_, normal_;
    std::deque<std::uint64_t> high_order_, normal_order_;
    std::list<std::string> rotation_;
    SchedulingPolicy policy_;
    std::uint64_t next_ = 0;

    static std::size_t find_job(const std::deque<Task>& queue, const std::string& id) {
        std::size_t index = 0;
        while (index < queue.size() && queue[index].job->id != id) ++index;
        return index;
    }
public:
    explicit PolicyQueue(SchedulingPolicy policy = SchedulingPolicy::Priority) : policy_(policy) {}

    // Strong exception guarantee: a failed push changes neither tasks nor
    // sequence/ring metadata. Retried tiles receive a new enqueue sequence.
    void push(Task task, bool high) {
        if (!task.job) throw std::invalid_argument("policy task has no job");
        if (next_ == std::numeric_limits<std::uint64_t>::max())
            throw std::overflow_error("policy enqueue sequence exhausted");
        auto& queue = high ? high_ : normal_;
        auto& sequence = high ? high_order_ : normal_order_;
        const bool new_job = policy_ == SchedulingPolicy::RoundRobin &&
            std::find(rotation_.begin(), rotation_.end(), task.job->id) == rotation_.end();
        if (new_job) rotation_.push_back(task.job->id);
        try { sequence.push_back(next_); }
        catch (...) { if (new_job) rotation_.pop_back(); throw; }
        try { queue.push_back(std::move(task)); }
        catch (...) {
            sequence.pop_back();
            if (new_job) rotation_.pop_back();
            throw;
        }
        ++next_;
    }
    bool empty() const { return high_.empty() && normal_.empty(); }
    std::size_t size() const { return high_.size() + normal_.size(); }
    const std::deque<Task>& high_queue() const { return high_; }
    const std::deque<Task>& normal_queue() const { return normal_; }
    Task pop() {
        if (empty()) throw std::out_of_range("empty policy queue");
        std::size_t hi = 0, ni = 0;
        if (policy_ == SchedulingPolicy::RoundRobin) {
            hi = find_job(high_, rotation_.front());
            ni = find_job(normal_, rotation_.front());
        }
        bool take_high = hi < high_.size();
        if (policy_ != SchedulingPolicy::Priority && take_high && ni < normal_.size())
            take_high = high_order_[hi] < normal_order_[ni];
        auto& queue = take_high ? high_ : normal_;
        auto& sequence = take_high ? high_order_ : normal_order_;
        const auto index = take_high ? hi : ni;
        Task task = std::move(queue[index]);
        queue.erase(queue.begin() + static_cast<typename std::deque<Task>::difference_type>(index));
        sequence.erase(sequence.begin() + static_cast<std::deque<std::uint64_t>::difference_type>(index));
        if (policy_ == SchedulingPolicy::RoundRobin) {
            const auto& id = rotation_.front();
            if (find_job(high_, id) < high_.size() || find_job(normal_, id) < normal_.size())
                rotation_.splice(rotation_.end(), rotation_, rotation_.begin());
            else rotation_.pop_front();
        }
        return task;
    }
    void remove_job(const std::string& id) {
        for (bool high : {false, true}) {
            auto& queue = high ? high_ : normal_;
            auto& sequence = high ? high_order_ : normal_order_;
            for (std::size_t i = queue.size(); i > 0; --i) {
                if (queue[i - 1].job->id != id) continue;
                queue.erase(queue.begin() + static_cast<typename std::deque<Task>::difference_type>(i - 1));
                sequence.erase(sequence.begin() + static_cast<std::deque<std::uint64_t>::difference_type>(i - 1));
            }
        }
        rotation_.remove(id);
    }
};
}
