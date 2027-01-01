#include "deferred.hpp"

#include <chrono>
#include <condition_variable>
#include <cstring>
#include <iostream>
#include <map>
#include <mutex>
#include <system_error>
#include <thread>
#include <utility>

namespace {

constexpr int kMaxBackground = 2;
constexpr auto kShutdownWait = std::chrono::seconds(15);

struct Pending {
    unsigned long conn_id;
    DeferredFinish finish;
};

struct mg_mgr *g_mgr = nullptr;
unsigned long g_listener_id = 0;

// Shared between the loop and worker threads.
std::mutex g_mutex;
std::condition_variable g_idle;
int g_running = 0;
int g_background = 0;
std::string g_hardware_label;

// Event-loop thread only.
std::map<unsigned long, Pending> g_pending;
unsigned long g_next_id = 1;

struct mg_connection *find_connection(struct mg_mgr *mgr, unsigned long id) {
    for (struct mg_connection *c = mgr->conns; c != nullptr; c = c->next) {
        if (c->id == id && !c->is_closing && !c->is_draining) return c;
    }
    return nullptr;
}

void run_finish(struct mg_mgr *mgr, unsigned long job_id) {
    auto it = g_pending.find(job_id);
    if (it == g_pending.end()) return;
    Pending pending = std::move(it->second);
    g_pending.erase(it);
    struct mg_connection *target = find_connection(mgr, pending.conn_id);
    try {
        pending.finish(target);
    } catch (const std::exception &e) {
        std::cerr << "deferred: finish failed: " << e.what() << std::endl;
        if (target) {
            mg_http_reply(target, 500, "Content-Type: application/json\r\n",
                          "{\"error\":\"internal\",\"message\":\"action finished abnormally\"}\n");
        }
    }
}

void run_work(const DeferredWork &work) {
    try {
        work();
    } catch (const std::exception &e) {
        std::cerr << "deferred: work failed: " << e.what() << std::endl;
    } catch (...) {
        std::cerr << "deferred: work failed" << std::endl;
    }
}

// Starts the thread. The caller holds no lock and has already counted the job.
bool launch(unsigned long job_id, DeferredWork work, bool hardware) {
    try {
        std::thread([job_id, work = std::move(work), hardware] {
            run_work(work);
            {
                std::lock_guard<std::mutex> lock(g_mutex);
                if (hardware) g_hardware_label.clear();
                else --g_background;
            }
            mg_wakeup(g_mgr, g_listener_id, &job_id, sizeof(job_id));
            std::lock_guard<std::mutex> lock(g_mutex);
            --g_running;
            g_idle.notify_all();
        }).detach();
        return true;
    } catch (const std::system_error &e) {
        std::cerr << "deferred: cannot start a thread: " << e.what() << std::endl;
        return false;
    }
}

DeferredStart start(struct mg_connection *c, const std::string *label, DeferredWork work,
                    DeferredFinish finish) {
    if (g_mgr == nullptr) {
        // Not initialised (unit-test servers): behave synchronously.
        run_work(work);
        finish(c);
        return DeferredStart::Started;
    }
    const bool hardware = label != nullptr;
    {
        std::lock_guard<std::mutex> lock(g_mutex);
        if (hardware && !g_hardware_label.empty()) return DeferredStart::Busy;
        if (!hardware && g_background >= kMaxBackground) return DeferredStart::Full;
        if (hardware) g_hardware_label = *label;
        else ++g_background;
        ++g_running;
    }
    const unsigned long job_id = g_next_id++;
    g_pending[job_id] = Pending{c ? c->id : 0, std::move(finish)};
    if (!launch(job_id, std::move(work), hardware)) {
        g_pending.erase(job_id);
        std::lock_guard<std::mutex> lock(g_mutex);
        if (hardware) g_hardware_label.clear();
        else --g_background;
        --g_running;
        return hardware ? DeferredStart::Busy : DeferredStart::Full;
    }
    return DeferredStart::Started;
}

}  // namespace

void deferred_init(struct mg_mgr *mgr, unsigned long listener_id) {
    if (!mg_wakeup_init(mgr)) {
        std::cerr << "deferred: wakeup pipe unavailable; slow actions will run inline" << std::endl;
        return;
    }
    g_mgr = mgr;
    g_listener_id = listener_id;
}

DeferredStart deferred_hardware(struct mg_connection *c, const std::string &label,
                                DeferredWork work, DeferredFinish finish) {
    return start(c, &label, std::move(work), std::move(finish));
}

DeferredStart deferred_background(struct mg_connection *c, DeferredWork work,
                                  DeferredFinish finish) {
    return start(c, nullptr, std::move(work), std::move(finish));
}

bool deferred_background_full() {
    std::lock_guard<std::mutex> lock(g_mutex);
    return g_mgr != nullptr && g_background >= kMaxBackground;
}

std::string deferred_hardware_label() {
    std::lock_guard<std::mutex> lock(g_mutex);
    return g_hardware_label;
}

bool deferred_handle_event(struct mg_connection *c, int ev, void *ev_data) {
    if (ev != MG_EV_WAKEUP || g_mgr == nullptr || c->id != g_listener_id) return false;
    const struct mg_str *data = static_cast<const struct mg_str *>(ev_data);
    // One datagram is one completion: the job id. Should several ever arrive in
    // one read, each further record is the listener id followed by a job id.
    const size_t word = sizeof(unsigned long);
    size_t offset = 0;
    while (offset + word <= data->len) {
        unsigned long job_id = 0;
        std::memcpy(&job_id, data->buf + offset, word);
        run_finish(c->mgr, job_id);
        offset += 2 * word;
    }
    return true;
}

void deferred_shutdown() {
    std::unique_lock<std::mutex> lock(g_mutex);
    if (!g_idle.wait_for(lock, kShutdownWait, [] { return g_running == 0; })) {
        std::cerr << "deferred: exiting with " << g_running << " action(s) still running" << std::endl;
    }
}
