#pragma once

#include "vendor/mongoose.h"

#include <functional>
#include <string>

// Slow work (GPIO pulses with settle delays, USB gadget rebinding, password
// hashing) runs on its own thread so the event loop keeps serving keyboard,
// mouse, keepalive and status traffic while it happens.
//
// `work` runs on the worker thread and must not touch connections or any
// loop-owned state. `finish` runs afterwards on the event-loop thread. Its
// connection argument is null when the client went away in the meantime, so
// audit records and other bookkeeping still happen.
using DeferredWork = std::function<void()>;
using DeferredFinish = std::function<void(struct mg_connection *)>;

enum class DeferredStart { Started, Busy, Full };

// Without this call (unit-test servers), work runs inline and finish follows
// immediately. `listener_id` is the HTTP listener's connection id; completion
// wakeups are delivered to it because it outlives every request.
void deferred_init(struct mg_mgr *mgr, unsigned long listener_id);

// Hardware actions are exclusive: one at a time across the whole server,
// described by `label` ("power cycle"). Busy means another one is running.
DeferredStart deferred_hardware(struct mg_connection *c, const std::string &label,
                                DeferredWork work, DeferredFinish finish);

// Other slow work, at most a couple at once. Full means the limit is reached.
DeferredStart deferred_background(struct mg_connection *c, DeferredWork work,
                                  DeferredFinish finish);

// Whether deferred_background() would answer Full. Event-loop thread only: work starts only
// there, so a slot found free stays free until the caller takes it.
bool deferred_background_full();

// The running hardware action's label, or "" when none. Safe from any thread.
std::string deferred_hardware_label();

// Call from the event handler; returns true when the event was a completion.
bool deferred_handle_event(struct mg_connection *c, int ev, void *ev_data);

// Waits (bounded) for running work so a pin is never left mid-pulse at exit.
void deferred_shutdown();
