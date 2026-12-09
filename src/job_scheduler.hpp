#pragma once

#include "scheduler.hpp"
#ifdef OS_EXTENSIONS
#include "../extensions/recovery/state.hpp"
#endif

#include <future>
#include <memory>
#include <stdexcept>

struct JobCancelled : std::runtime_error {
    JobCancelled() : std::runtime_error("job cancelled") {}
};

using EventCallback = std::function<void(const std::string&)>;

// Callbacks run serially in the scheduler. They must return without waiting for
// another scheduler operation or calling submit recursively.
class SharedScheduler {
public:
    explicit SharedScheduler(const std::filesystem::path& executable, unsigned workers = 4);
    ~SharedScheduler();
    SharedScheduler(const SharedScheduler&) = delete;
    SharedScheduler& operator=(const SharedScheduler&) = delete;

    std::future<SchedulerResult> submit(std::string job_id, Image source, Operation operation,
                                        bool high, TileCommit commit, EventCallback on_event,
                                        bool inject_failure = false
#ifdef OS_EXTENSIONS
                                        , const os_ext::ResumeState* resume = nullptr
#endif
                                        );
    bool cancel(const std::string& job_id);
    bool terminate_worker(unsigned long pid);
    std::vector<unsigned long> busy_pids() const;
    std::string snapshot() const;
    unsigned delay() const;
    void set_delay(unsigned milliseconds);

#ifdef OS_EXTENSIONS
    std::string policy_name() const;
    unsigned aging_ms() const;
#endif

private:
    struct State;
    std::unique_ptr<State> state_;
};
