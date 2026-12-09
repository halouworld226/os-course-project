#include "image.hpp"
#include "net.hpp"
#include "storage.hpp"
#include "worker.hpp"
#include "scheduler.hpp"
#include "job_scheduler.hpp"
#ifdef OS_EXTENSIONS
#include "../extensions/scheduling/policy_queue.hpp"
#endif

#include <charconv>
#include <chrono>
#include <condition_variable>
#include <csignal>
#include <deque>
#include <iostream>
#include <algorithm>
#include <future>
#include <map>
#include <mutex>
#include <sstream>
#include <stdexcept>
#include <string_view>

namespace {

unsigned max_outstanding_jobs() {
    const char* value = std::getenv("OS_MAX_JOBS");
    if (!value) return 8;
    unsigned count = 0;
    const auto parsed = std::from_chars(value, value + std::char_traits<char>::length(value), count);
    if (parsed.ec != std::errc{} || *parsed.ptr != '\0' || count < 1 || count > 80)
        throw std::runtime_error("OS_MAX_JOBS must be between 1 and 80");
    return count;
}

std::string json_string(const std::string& value) {
    constexpr char hex[] = "0123456789abcdef";
    std::string result = "\"";
    for (const unsigned char c : value) {
        if (c == '"' || c == '\\') { result += '\\'; result += static_cast<char>(c); }
        else if (c < 0x20) { result += "\\u00"; result += hex[c >> 4]; result += hex[c & 15]; }
        else result += static_cast<char>(c);
    }
    return result + '"';
}

struct LiveJob {
    std::string operation;
    std::string priority;
    unsigned total = 0;
    unsigned complete = 0;
    std::vector<std::string> events;
    std::string state = "queued";
    unsigned width = 0;
    unsigned height = 0;
    std::string owner;
    unsigned dropped_events = 0;
};

std::string snapshot(const std::string& id, const LiveJob& job, bool complete) {
    std::ostringstream json;
    json << "{\"job_id\":\"" << id << "\",\"operation\":\"" << job.operation
         << "\",\"priority\":\"" << job.priority << "\",\"state\":\"" << (complete ? "complete" : job.state)
         << "\",\"width\":" << job.width << ",\"height\":" << job.height
         << ",\"tile_total\":" << job.total << ",\"tile_complete\":" << job.complete
         << ",\"events_truncated\":" << (job.dropped_events ? "true" : "false") << ",\"events\":[";
    for (std::size_t i = 0; i < job.events.size(); ++i) {
        if (i) json << ',';
        json << job.events[i];
    }
    json << "]}";
    return json.str();
}

class JobService {
public:
    JobService(JobStore& store, const std::filesystem::path& executable, unsigned workers)
        : store_(store), scheduler_(std::make_unique<SharedScheduler>(executable, workers)) {
        background_.reserve(max_outstanding_jobs());
#ifdef OS_EXTENSIONS
        for (const auto& job : store_.recovery().scan()) {
            try { submit(job.operation, job.source, job.high, false, false, job.owner, &job); }
            catch (const std::exception& error) { std::cerr << "recovery " << job.id << ": " << error.what() << '\n'; }
        }
#endif
    }

    ~JobService() {
        for (auto& task : background_) task.wait();
        scheduler_.reset();
    }

    std::string submit(Operation operation, const Bytes& source, bool high, bool inject_failure, bool wait,
                       const std::string& owner
#ifdef OS_EXTENSIONS
                       , const os_ext::RecoveredJob* recovered = nullptr
#endif
                       ) {
        std::unique_lock<std::mutex> submit_lock(submit_mutex_);
        background_.erase(std::remove_if(background_.begin(), background_.end(), [](auto& task) {
            return task.wait_for(std::chrono::seconds(0)) == std::future_status::ready;
        }), background_.end());
        if (background_.size() >= max_outstanding_jobs()) throw std::runtime_error("too many jobs outstanding");
        auto image = decode_ppm(source);
        const auto tiles = partition(image);
        const std::string name = operation == Operation::grayscale ? "grayscale" : "invert";
        const std::string priority = high ? "high" : "normal";
        std::ostringstream description;
        description << "{\"operation\":\"" << name << "\",\"priority\":\"" << priority << "\",\"width\":" << image.width
                    << ",\"height\":" << image.height << ",\"tile_total\":" << tiles.size() << '}';
        const auto id =
#ifdef OS_EXTENSIONS
            recovered ? recovered->id :
#endif
            store_.create_job(source, description.str(), owner);
        try {
#ifdef OS_EXTENSIONS
            if (!recovered) store_.recovery().prepare(id, operation, high, static_cast<unsigned>(tiles.size()));
#endif
            {
                std::lock_guard<std::mutex> lock(mutex_);
                jobs_.emplace(id, LiveJob{name, priority, static_cast<unsigned>(tiles.size()), 0, {}, "queued",
                                          image.width, image.height, owner});
#ifdef OS_EXTENSIONS
                if (recovered) {
                    auto& live = jobs_.at(id);
                    live.events = recovered->resume.events;
                    live.complete = static_cast<unsigned>(std::count_if(recovered->resume.pixels.begin(),
                        recovered->resume.pixels.end(), [](const auto& pixels) { return !pixels.empty(); }));
                }
#endif
            }
            std::promise<void> admitted;
            auto admission = admitted.get_future();
            // Start the owner of finalization/cleanup BEFORE work can enter the
            // scheduler. If thread creation fails, no callback is in flight.
            auto task = std::async(std::launch::async,
                [this, id, image = std::move(image), operation, high, inject_failure,
                 admitted = std::move(admitted)
#ifdef OS_EXTENSIONS
                 , resuming = recovered != nullptr, resume = recovered ? recovered->resume : os_ext::ResumeState{}
#endif
                 ]() mutable {
                bool queued = false;
                try {
                    auto result_future = scheduler_->submit(id, std::move(image), operation, high,
                        [this, id](const Tile& tile, const Bytes& pixels) { store_.save_tile(id, tile.id, pixels); },
                        [this, id](const std::string& event) {
#ifdef OS_EXTENSIONS
                            store_.recovery().record(id, event);
#endif
                            std::lock_guard<std::mutex> lock(mutex_);
                            auto& job = jobs_.at(id);
                            job.state = "running";
                            job.events.push_back(event);
                            if (event.find("\"event\":\"tile_committed\"") != std::string::npos) ++job.complete;
                            std::cerr << event << '\n';
                        }, inject_failure
#ifdef OS_EXTENSIONS
                        , resuming ? &resume : nullptr
#endif
                        );
                    queued = true;
                    admitted.set_value();
                    const auto result = result_future.get();
                    std::string status;
                    {
                        std::lock_guard<std::mutex> lock(mutex_);
                        status = snapshot(id, jobs_.at(id), true);
                    }
                    store_.finish(id, encode_ppm(result.image), status);
#ifdef OS_EXTENSIONS
                    store_.recovery().forget(id);
#endif
                    std::lock_guard<std::mutex> lock(mutex_);
                    jobs_.erase(id);
                } catch (const JobCancelled&) {
                    try {
                        store_.abort(id);
#ifdef OS_EXTENSIONS
                        store_.recovery().forget(id);
#endif
                    } catch (...) {
                        record_terminal(id, "failed");
                        throw;
                    }
                    record_terminal(id, "cancelled");
                    throw;
                } catch (...) {
                    if (!queued) admitted.set_exception(std::current_exception());
                    try { store_.abort(id); }
                    catch (const std::exception& error) { std::cerr << "abort cleanup: " << error.what() << '\n'; }
#ifdef OS_EXTENSIONS
                    store_.recovery().forget(id);
#endif
                    record_terminal(id, "failed");
                    throw;
                }
            }).share();
            background_.push_back(task);
            // Preserve submission FIFO even though admission runs in the new
            // thread. Capacity was reserved, so storing its future cannot grow.
            admission.get();
            submit_lock.unlock();
            if (wait) task.get();
        } catch (const JobCancelled&) {
            throw;
        } catch (...) {
            try { store_.abort(id); }
            catch (const std::exception& error) { std::cerr << "abort cleanup: " << error.what() << '\n'; }
#ifdef OS_EXTENSIONS
            store_.recovery().forget(id);
#endif
            record_terminal(id, "failed");
            throw;
        }
        return id;
    }

    Bytes status(const std::string& id) {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            const auto found = jobs_.find(id);
            if (found != jobs_.end()) {
                const auto json = snapshot(id, found->second, false);
                return Bytes(json.begin(), json.end());
            }
        }
        return store_.status(id);
    }

    void authorize(const std::string& id, const std::string& user) {
        if (user == "admin") return;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            const auto found = jobs_.find(id);
            if (found != jobs_.end()) {
                if (found->second.owner != user) throw std::runtime_error("permission denied");
                return;
            }
        }
        if (store_.owner(id) != user) throw std::runtime_error("permission denied");
    }

    Bytes cancel(const std::string& id, const std::string& user) {
        // Admission publishes the job before returning its ID. Serialize repeated
        // cancellations until cleanup has published the final diagnostic state.
        std::lock_guard<std::mutex> admission(submit_mutex_);
        authorize(id, user);
        const bool accepted = scheduler_->cancel(id);
        std::unique_lock<std::mutex> lock(mutex_);
        if (accepted) {
            terminal_changed_.wait(lock, [&] {
                return jobs_.at(id).state == "cancelled" || jobs_.at(id).state == "failed";
            });
        }
        const auto found = jobs_.find(id);
        if (found == jobs_.end() || found->second.state != "cancelled")
            throw std::runtime_error("job cannot be cancelled");
        const auto json = snapshot(id, found->second, false);
        return Bytes(json.begin(), json.end());
    }

    Bytes active() {
        std::lock_guard<std::mutex> lock(mutex_);
        std::string json = "{\"jobs\":[";
        bool first = true;
        for (const auto& item : jobs_) {
            if (item.second.state == "failed" || item.second.state == "cancelled") continue;
            if (!first) json += ',';
            first = false;
            json += snapshot(item.first, item.second, false);
        }
        json += "]}";
        return Bytes(json.begin(), json.end());
    }

    unsigned delay() const { return scheduler_->delay(); }
    void set_delay(unsigned milliseconds) { scheduler_->set_delay(milliseconds); }
#ifdef OS_EXTENSIONS
    std::string policy_name() const { return scheduler_->policy_name(); }
    unsigned aging_ms() const { return scheduler_->aging_ms(); }
#endif
    bool terminate(unsigned long pid) { return scheduler_->terminate_worker(pid); }

    Bytes queues() {
        const auto json = scheduler_->snapshot();
        return Bytes(json.begin(), json.end());
    }

private:
    void record_terminal(const std::string& id, const char* state) {
        std::lock_guard<std::mutex> lock(mutex_);
        const auto found = jobs_.find(id);
        if (found == jobs_.end() || found->second.state == "failed" || found->second.state == "cancelled") return;
        auto& job = found->second;
        job.state = state;
        terminal_changed_.notify_all();
        if (job.events.size() > 64) {
            job.dropped_events = static_cast<unsigned>(job.events.size() - 64);
            job.events.erase(job.events.begin(), job.events.end() - 64);
        }
        terminal_history_.push_back(id);
        if (terminal_history_.size() > 16) {
            jobs_.erase(terminal_history_.front());
            terminal_history_.pop_front();
        }
    }

    JobStore& store_;
    std::unique_ptr<SharedScheduler> scheduler_;
    std::mutex mutex_;
    std::map<std::string, LiveJob> jobs_;
    std::deque<std::string> terminal_history_;
    std::condition_variable terminal_changed_;
    std::mutex submit_mutex_;
    std::vector<std::shared_future<void>> background_;
};

void serve(RequestStream& client, JobStore& store, JobService& service, bool authentication_required = false) {
    Bytes reply;
    try {
        auto command = client.read_line();
        std::string user = "admin";
        if (command.rfind("AUTH ", 0) == 0) {
            std::istringstream auth(command.substr(5));
            std::string password, extra;
            auth >> user >> password;
            command = client.read_line();
            if ((user != "alice" && user != "bob" && user != "admin") || password != "demo123" || (auth >> extra)) {
                if (command.rfind("SUBMIT ", 0) == 0 || command.rfind("ENQUEUE ", 0) == 0) client.read_payload();
                throw std::runtime_error("invalid credentials");
            }
        } else if (authentication_required) {
            throw std::runtime_error("authentication required");
        }
        if (command.rfind("SUBMIT ", 0) == 0 || command.rfind("ENQUEUE ", 0) == 0) {
            const auto source = client.read_payload();
            const bool wait = command.rfind("SUBMIT ", 0) == 0;
            std::istringstream tokens(command.substr(wait ? 7 : 8));
            std::string operation_name;
            tokens >> operation_name;
            if (operation_name != "GRAYSCALE" && operation_name != "INVERT") throw std::runtime_error("unknown operation");
            bool high = false;
            bool inject_failure = false;
            for (std::string flag; tokens >> flag;) {
                if (flag == "HIGH" && !high) high = true;
                else if (flag == "FAULT" && !inject_failure) inject_failure = true;
                else throw std::runtime_error("invalid submit flag");
            }
            const auto operation = operation_name == "GRAYSCALE" ? Operation::grayscale : Operation::invert;
            const auto id = service.submit(operation, source, high, inject_failure, wait, user);
            reply.assign(id.begin(), id.end());
        } else if (command.rfind("CANCEL ", 0) == 0) {
            reply = service.cancel(command.substr(7), user);
        } else if (command.rfind("REMOVE ", 0) == 0) {
            store.remove_completed(command.substr(7), user);
            const std::string result = "{\"removed\":true}";
            reply.assign(result.begin(), result.end());
        } else if (command.rfind("STATUS ", 0) == 0) {
            service.authorize(command.substr(7), user);
            reply = service.status(command.substr(7));
        } else if (command.rfind("GET ", 0) == 0) {
            service.authorize(command.substr(4), user);
            reply = store.download(command.substr(4));
        } else if (command.rfind("SOURCE ", 0) == 0) {
            service.authorize(command.substr(7), user);
            reply = store.source(command.substr(7));
        } else if (command == "LIST") {
            std::string json = "{\"jobs\":[";
            bool first = true;
            for (const auto& item : store.completed_jobs(user)) {
                if (!first) json += ',';
                first = false;
                json += "{\"job_id\":\"" + item.first + "\",\"owner\":\"" + item.second + "\"}";
            }
            json += "]}";
            reply.assign(json.begin(), json.end());
#ifdef OS_EXTENSIONS
        } else if (command == "EXTENSIONS") {
            if (user != "admin") throw std::runtime_error("administrator required");
            const auto policy_name = service.policy_name();
            const auto stats = store.filesystem().cache_statistics();
            std::ostringstream json;
            json << "{\"policy\":\"" << policy_name << "\",\"aging_ms\":" << service.aging_ms()
                 << ",\"recovery\":" << (store.recovery().enabled() ? "true" : "false")
                 << ",\"cache\":{\"capacity\":" << stats.capacity << ",\"entries\":" << stats.entries
                 << ",\"hits\":" << stats.hits << ",\"misses\":" << stats.misses << ",\"disk_reads\":" << stats.disk_reads
                 << ",\"evictions\":" << stats.evictions << ",\"invalidations\":" << stats.invalidations << "}}";
            const auto value = json.str();
            reply.assign(value.begin(), value.end());
#endif
        } else if (command == "CONFIG" || command.rfind("DELAY ", 0) == 0) {
            if (user != "admin") throw std::runtime_error("administrator required");
            if (command != "CONFIG") {
                unsigned delay = 0;
                const auto value = std::string_view(command).substr(6);
                const auto parsed = std::from_chars(value.data(), value.data() + value.size(), delay);
                if (parsed.ec != std::errc{} || parsed.ptr != value.data() + value.size() || delay > 2000)
                    throw std::runtime_error("delay must be 0..2000");
                service.set_delay(delay);
            }
            const auto json = "{\"delay_ms\":" + std::to_string(service.delay()) + "}";
            reply.assign(json.begin(), json.end());
        } else if (command == "ACTIVE") {
            if (user != "admin") throw std::runtime_error("administrator required");
            reply = service.active();
        } else if (command == "INODES") {
            if (user != "admin") throw std::runtime_error("administrator required");
            const auto stats = store.filesystem().statistics();
            const auto entries = store.filesystem().inode_entries();
            const auto bank_bytes = ((16 + (stats.data_blocks + 7) / 8 + 8192 * 96 + 4095) / 4096) * 4096;
            std::ostringstream json;
            json << "{\"capacity\":" << stats.capacity << ",\"used\":" << stats.used_inodes
                 << ",\"total\":8192,\"free_blocks\":" << stats.free_blocks
                 << ",\"data_blocks\":" << stats.data_blocks << ",\"block_bytes\":4096"
                 << ",\"super_bytes\":4096,\"bank_bytes\":" << bank_bytes << ",\"inodes\":[";
            for (std::size_t i = 0; i < entries.size(); ++i) {
                if (i) json << ',';
                const auto& entry = entries[i];
                json << "{\"id\":" << entry.id << ",\"kind\":" << entry.kind
                     << ",\"parent\":" << entry.parent << ",\"size\":" << entry.size
                     << ",\"blocks\":" << entry.blocks << ",\"name\":" << json_string(entry.name) << '}';
            }
            json << "]}";
            const auto value = json.str();
            reply.assign(value.begin(), value.end());
        } else if (command == "QUEUES") {
            if (user != "admin") throw std::runtime_error("administrator required");
            reply = service.queues();
        } else if (command.rfind("KILL ", 0) == 0) {
            if (user != "admin") throw std::runtime_error("administrator required");
            unsigned long pid = 0;
            const auto value = std::string_view(command).substr(5);
            const auto result = std::from_chars(value.data(), value.data() + value.size(), pid);
            if (result.ec != std::errc{} || result.ptr != value.data() + value.size() || !service.terminate(pid)) {
                throw std::runtime_error("PID is not a busy owned worker");
            }
            const std::string json = "{\"terminated\":true}";
            reply.assign(json.begin(), json.end());
        } else if (command.rfind("TILE ", 0) == 0) {
            std::istringstream args(command.substr(5));
            std::string id, number, extra;
            args >> id >> number;
            unsigned tile = 0;
            const auto parsed = std::from_chars(number.data(), number.data() + number.size(), tile);
            if (id.empty() || parsed.ec != std::errc{} || parsed.ptr != number.data() + number.size() || (args >> extra)) {
                throw std::runtime_error("invalid tile request");
            }
            service.authorize(id, user);
            reply = store.tile(id, tile);
        } else {
            throw std::runtime_error("unknown command");
        }
    } catch (const std::exception& error) {
        std::cerr << "request failed: " << error.what() << '\n';
        const std::string message = "request failed; see server log";
        client.write_line("ERR\n");
        client.write_payload(Bytes(message.begin(), message.end()));
        return;
    }
    client.write_line("OK\n");
    client.write_payload(reply);
}

unsigned parse_port(std::string_view value) {
    unsigned port = 0;
    const auto end = value.data() + value.size();
    const auto parsed = std::from_chars(value.data(), end, port);
    if (parsed.ec != std::errc{} || parsed.ptr != end || port > 65535) throw std::runtime_error("invalid port");
    return port;
}

} // namespace

int main(int argc, char** argv) {
#ifdef SIGPIPE
    std::signal(SIGPIPE, SIG_IGN);
#endif
    if (argc == 2 && std::string_view(argv[1]) == "--worker") return worker_main();
    if (argc != 3) {
        std::cerr << "usage: os_server PORT|--stdio|--session DATA_DIRECTORY\n";
        return 2;
    }
    try {
        const auto executable = std::filesystem::absolute(argv[0]);
        JobStore store(argv[2]);
        unsigned worker_count = 4;
        if (const char* configured = std::getenv("OS_WORKERS")) {
            const auto parsed = std::from_chars(configured, configured + std::char_traits<char>::length(configured), worker_count);
            if (parsed.ec != std::errc{} || *parsed.ptr != '\0' || worker_count == 0 || worker_count > 50)
                throw std::runtime_error("OS_WORKERS must be between 1 and 50");
        }
        JobService service(store, executable, worker_count);
        if (std::string_view(argv[1]) == "--session") {
            StdioStream client;
            while (client.has_next()) {
                serve(client, store, service);
                client.flush();
            }
            return 0;
        }
        if (std::string_view(argv[1]) == "--stdio") {
            StdioStream client;
            serve(client, store, service);
            client.flush();
            return 0;
        }
        TcpListener listener(parse_port(argv[1]));
        std::cout << "PORT " << listener.port() << std::endl;
        std::vector<std::future<void>> requests;
        for (;;) {
            auto client = listener.accept_client();
            requests.erase(std::remove_if(requests.begin(), requests.end(), [](auto& request) {
                return request.wait_for(std::chrono::seconds(0)) == std::future_status::ready;
            }), requests.end());
            if (requests.size() >= 8) {
                reject_overloaded(client);
                continue;
            }
            requests.push_back(std::async(std::launch::async, [connection = std::move(client), &store, &service]() mutable {
                try { serve(connection, store, service, true); }
                catch (const std::exception& error) { std::cerr << "client connection: " << error.what() << '\n'; }
            }));
        }
    } catch (const std::exception& error) {
        std::cerr << "server: " << error.what() << '\n';
        return 1;
    }
}
