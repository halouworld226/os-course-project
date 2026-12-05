#include "job_scheduler.hpp"
#include "worker.hpp"
#ifdef OS_EXTENSIONS
#include "../extensions/scheduling/policy_queue.hpp"
#endif

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <condition_variable>
#include <deque>
#include <exception>
#include <mutex>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <unordered_map>
#include <utility>

struct SharedScheduler::State {
    struct Job {
        std::string id;
        Image source;
        Operation operation;
        bool high;
        bool inject_failure;
        bool inject_halfway = false;
        bool injected = false;
        bool failed = false;
        std::vector<Tile> tiles;
        std::vector<unsigned> attempts;
        std::vector<bool> committed;
        std::size_t remaining;
        TileCommit commit;
        EventCallback on_event;
        SchedulerResult result;
        std::promise<SchedulerResult> promise;
    };

    struct Task {
        std::shared_ptr<Job> job;
        unsigned tile_id;
        std::chrono::steady_clock::time_point queued_at;
        unsigned long long sequence;
    };

    struct BusyWorker {
        Worker* process;
        std::string job_id;
        unsigned tile_id;
        unsigned attempt;
        unsigned slot;
    };

    std::filesystem::path executable;
    std::vector<std::unique_ptr<Worker>> workers;
    std::vector<std::thread> threads;
#ifdef OS_EXTENSIONS
    os_ext::PolicyQueue<Task> ready{os_ext::scheduling_policy_from_env()};
#else
    std::deque<Task> high_queue;
    std::deque<Task> normal_queue;
#endif
    std::mutex mutex;
    std::condition_variable changed;
    std::unordered_map<unsigned long, BusyWorker> busy;
    std::unordered_map<std::string, std::shared_ptr<Job>> active_jobs;
    bool stopping = false;
    bool demo_failure_injected = false;
    unsigned long long next_sequence = 0;
    std::chrono::seconds aging_interval{2};
    unsigned aging_levels = 2;

    explicit State(std::filesystem::path path, unsigned count) : executable(std::move(path)) {
        if (count == 0 || count > 16) throw std::runtime_error("worker count must be 1..16");
        for (unsigned slot = 0; slot < count; ++slot) workers.push_back(std::make_unique<Worker>(executable));
        try {
            for (unsigned slot = 0; slot < count; ++slot) threads.emplace_back([this, slot] { run_slot(slot); });
        } catch (...) {
            shutdown();
            throw;
        }
    }

    void shutdown() noexcept {
        {
            std::lock_guard<std::mutex> lock(mutex);
            stopping = true;
        }
        changed.notify_all();
        for (auto& thread : threads) if (thread.joinable()) thread.join();
    }

    ~State() { shutdown(); }

    void emit(Job& job, const char* name, unsigned tile_id, unsigned attempt, unsigned long pid) {
        const auto& tile = job.tiles[tile_id];
        const auto timestamp = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        std::ostringstream json;
        json << "{\"event\":\"" << name << "\",\"job_id\":\"" << job.id << "\",\"tile_id\":" << tile.id
             << ",\"attempt_id\":" << attempt << ",\"worker_pid\":" << pid << ",\"timestamp_ms\":" << timestamp
             << ",\"x\":" << tile.x << ",\"y\":" << tile.y << ",\"width\":" << tile.width
             << ",\"height\":" << tile.height << ",\"priority\":\"" << (job.high ? "high" : "normal") << "\"}";
        job.result.events.push_back(json.str());
        if (job.on_event) job.on_event(job.result.events.back());
    }

    void fail(Job& job, std::exception_ptr error) {
        if (job.failed) return;
        job.failed = true;
        active_jobs.erase(job.id);
        job.promise.set_exception(error);
    }

    bool empty() const {
#ifdef OS_EXTENSIONS
        return ready.empty();
#else
        return high_queue.empty() && normal_queue.empty();
#endif
    }
    void enqueue(Task task, bool high) {
        task.queued_at = std::chrono::steady_clock::now();
        task.sequence = next_sequence++;
#ifdef OS_EXTENSIONS
        ready.push(std::move(task), high);
#else
        (high ? high_queue : normal_queue).push_back(std::move(task));
#endif
    }
    Task take() {
#ifdef OS_EXTENSIONS
        return ready.pop();
#else
        // Discrete aging: each full interval promotes one level. A waiting
        // normal task can eventually outrank newly arriving high-priority work.
        const auto now = std::chrono::steady_clock::now();
        auto score = [&](const Task& task) {
            const unsigned base = task.job->high ? aging_levels : 0;
            const auto waited = std::chrono::duration_cast<std::chrono::seconds>(now - task.queued_at).count();
            const unsigned age = static_cast<unsigned>(std::max<std::int64_t>(0, waited) / aging_interval.count());
            return base + age;
        };
        auto best = high_queue.begin();
        bool found = false;
        bool best_high = true;
        auto consider = [&](auto& queue, bool is_high) {
            for (auto it = queue.begin(); it != queue.end(); ++it) {
                if (!found || score(*it) > score(*best) ||
                    (score(*it) == score(*best) && it->sequence < best->sequence)) {
                    best = it;
                    found = true;
                    best_high = is_high;
                }
            }
        };
        consider(high_queue, true);
        consider(normal_queue, false);
        if (!found) throw std::out_of_range("empty scheduler queues");
        Task result = std::move(*best);
        if (best_high) high_queue.erase(best);
        else normal_queue.erase(best);
        return result;
#endif
    }

    void run_slot(unsigned slot) noexcept {
        for (;;) {
            Task task;
            unsigned attempt = 0;
            bool inject = false;
            {
                std::unique_lock<std::mutex> lock(mutex);
                changed.wait(lock, [&] { return stopping || !empty(); });
                if (empty()) break;
                task = take();
                if (task.job->failed) continue;
                auto& job = *task.job;
                inject = !job.injected && (job.inject_failure ||
                    (job.inject_halfway && !demo_failure_injected &&
                     job.remaining <= job.tiles.size() / 2));
                if (inject) job.injected = true;
                if (inject && job.inject_halfway) demo_failure_injected = true;
                try {
                    if (job.attempts[task.tile_id] >= 3) throw std::runtime_error("tile exhausted three attempts before restart");
                    attempt = ++job.attempts[task.tile_id];
                    if (!workers[slot]) workers[slot] = std::make_unique<Worker>(executable);
                    busy.emplace(workers[slot]->pid(), BusyWorker{workers[slot].get(), job.id, task.tile_id, attempt, slot});
                    emit(job, "tile_dispatched", task.tile_id, attempt, workers[slot]->pid());
                } catch (...) {
                    if (workers[slot]) busy.erase(workers[slot]->pid());
                    fail(job, std::current_exception());
                    continue;
                }
            }

            auto& job = *task.job;
            const auto& tile = job.tiles[task.tile_id];
            try {
                Bytes pixels;
                try {
                    pixels = workers[slot]->process(job.operation, extract_tile(job.source, tile), inject);
                    if (pixels.size() != static_cast<std::size_t>(tile.width) * tile.height * 3) {
                        throw std::runtime_error("worker returned an invalid tile length");
                    }
                } catch (...) {
                    const auto pid = workers[slot]->pid();
                    std::lock_guard<std::mutex> lock(mutex);
                    busy.erase(pid);
                    workers[slot].reset();
                    if (job.failed) continue;
                    emit(job, "worker_exit", task.tile_id, attempt, pid);
                    if (attempt >= 3) throw std::runtime_error("tile failed after three attempts");
                    enqueue(task, job.high);
                    emit(job, "tile_requeued", task.tile_id, attempt, pid);
                    changed.notify_all();
                    continue;
                }

                std::lock_guard<std::mutex> lock(mutex);
                busy.erase(workers[slot]->pid());
                if (job.failed) continue;
                if (job.committed[task.tile_id]) throw std::runtime_error("duplicate tile commit");
                job.commit(tile, pixels);
                place_tile(job.result.image, tile, pixels);
                job.committed[task.tile_id] = true;
                emit(job, "tile_committed", task.tile_id, attempt, workers[slot]->pid());
                if (--job.remaining == 0) {
                    active_jobs.erase(job.id);
                    job.promise.set_value(std::move(job.result));
                }
            } catch (...) {
                std::lock_guard<std::mutex> lock(mutex);
                if (workers[slot]) busy.erase(workers[slot]->pid());
                fail(job, std::current_exception());
            }
        }
        workers[slot].reset();
    }
};

SharedScheduler::SharedScheduler(const std::filesystem::path& executable, unsigned workers)
    : state_(std::make_unique<State>(executable, workers)) {}

SharedScheduler::~SharedScheduler() = default;

bool SharedScheduler::cancel(const std::string& job_id) {
    std::lock_guard<std::mutex> lock(state_->mutex);
    const auto found = state_->active_jobs.find(job_id);
    if (found == state_->active_jobs.end()) return false;
    auto job = found->second;
    // The same mutex guards dispatch, tile commit, and the last-tile promise.
    // In-flight workers retain their Job and discard their reply on return.
    state_->fail(*job, std::make_exception_ptr(JobCancelled{}));
#ifdef OS_EXTENSIONS
    state_->ready.remove_job(job_id);
#else
    auto& queue = job->high ? state_->high_queue : state_->normal_queue;
    queue.erase(std::remove_if(queue.begin(), queue.end(),
        [&](const State::Task& task) { return task.job == job; }), queue.end());
#endif
    return true;
}

bool SharedScheduler::terminate_worker(unsigned long pid) {
    std::lock_guard<std::mutex> lock(state_->mutex);
    const auto found = state_->busy.find(pid);
    if (found == state_->busy.end()) return false;
    found->second.process->terminate();
    return true;
}

std::vector<unsigned long> SharedScheduler::busy_pids() const {
    std::lock_guard<std::mutex> lock(state_->mutex);
    std::vector<unsigned long> result;
    for (const auto& entry : state_->busy) result.push_back(entry.first);
    return result;
}

std::string SharedScheduler::snapshot() const {
    std::lock_guard<std::mutex> lock(state_->mutex);
    std::ostringstream json;
    const auto write_queue = [&](const std::deque<State::Task>& queue) {
        json << '[';
        bool comma = false;
        for (const auto& task : queue) {
            if (task.job->failed) continue;
            if (comma) json << ',';
            comma = true;
            json << "{\"job_id\":\"" << task.job->id << "\",\"tile_id\":" << task.tile_id << '}';
        }
        json << ']';
    };
    json << "{\"high_queue\":";
#ifdef OS_EXTENSIONS
    write_queue(state_->ready.high_queue());
    json << ",\"normal_queue\":";
    write_queue(state_->ready.normal_queue());
#else
    write_queue(state_->high_queue);
    json << ",\"normal_queue\":";
    write_queue(state_->normal_queue);
#endif
    json << ",\"workers\":[";
    bool comma = false;
    for (const auto& entry : state_->busy) {
        if (comma) json << ',';
        comma = true;
        const auto& worker = entry.second;
        json << "{\"slot\":" << worker.slot << ",\"pid\":" << entry.first << ",\"job_id\":\"" << worker.job_id << "\",\"tile_id\":"
             << worker.tile_id << ",\"attempt_id\":" << worker.attempt << '}';
    }
    json << "],\"slots\":[";
    for (std::size_t slot = 0; slot < state_->workers.size(); ++slot) {
        if (slot) json << ',';
        const auto* process = state_->workers[slot].get();
        json << "{\"slot\":" << slot << ",\"pid\":" << (process ? process->pid() : 0) << '}';
    }
    json << "]}";
    return json.str();
}

std::future<SchedulerResult> SharedScheduler::submit(std::string job_id, Image source, Operation operation,
                                                    bool high, TileCommit commit, EventCallback on_event,
                                                    bool inject_failure
#ifdef OS_EXTENSIONS
                                                    , const os_ext::ResumeState* resume
#endif
                                                    ) {
    if (source.width == 0 || source.height == 0 || source.width > max_image_edge || source.height > max_image_edge ||
        source.pixels.size() != static_cast<std::size_t>(source.width) * source.height * 3 || !commit) {
        throw std::runtime_error("invalid image or tile commit callback");
    }
    if (job_id.empty() || job_id.find_first_not_of("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-_") != std::string::npos) {
        throw std::runtime_error("invalid scheduler job ID");
    }
    auto job = std::make_shared<State::Job>();
    job->id = std::move(job_id);
    job->source = std::move(source);
    job->operation = operation;
    job->high = high;
    job->inject_failure = inject_failure;
    const auto* halfway = std::getenv("OS_DEMO_AUTO_HALF");
    job->inject_halfway = halfway && std::string(halfway) == "1";
    job->tiles = partition(job->source);
    job->remaining = job->tiles.size();
    job->attempts.resize(job->remaining, 0);
    job->committed.resize(job->remaining, false);
    job->commit = std::move(commit);
    job->on_event = std::move(on_event);
    job->result.image = {job->source.width, job->source.height, Bytes(job->source.pixels.size())};
#ifdef OS_EXTENSIONS
    if (resume) {
        if (resume->pixels.size() != job->tiles.size() || resume->attempts.size() != job->tiles.size())
            throw std::runtime_error("invalid resumed scheduler geometry");
        job->attempts = resume->attempts;
        job->result.events = resume->events;
        for (const auto& tile : job->tiles) {
            const auto& pixels = resume->pixels[tile.id];
            if (pixels.empty()) continue;
            if (pixels.size() != static_cast<std::size_t>(tile.width) * tile.height * 3)
                throw std::runtime_error("invalid resumed scheduler tile");
            place_tile(job->result.image, tile, pixels);
            job->committed[tile.id] = true;
            --job->remaining;
        }
    }
#endif
    auto future = job->promise.get_future();
    {
        std::lock_guard<std::mutex> lock(state_->mutex);
        if (state_->stopping) throw std::runtime_error("scheduler is shutting down");
#ifndef OS_EXTENSIONS
        auto& ready = high ? state_->high_queue : state_->normal_queue;
        const auto old_size = ready.size();
#endif
        if (job->remaining && !state_->active_jobs.emplace(job->id, job).second)
            throw std::runtime_error("duplicate active job ID");
        try {
            for (std::size_t tile = 0; tile < job->tiles.size(); ++tile) {
                if (!job->committed[tile]) state_->enqueue({job, static_cast<unsigned>(tile), {}, 0}, high);
            }
        } catch (...) {
            state_->active_jobs.erase(job->id);
#ifdef OS_EXTENSIONS
            state_->ready.remove_job(job->id);
#else
            while (ready.size() > old_size) ready.pop_back();
#endif
            throw;
        }
        if (job->remaining == 0) job->promise.set_value(std::move(job->result));
    }
    state_->changed.notify_all();
    return future;
}
