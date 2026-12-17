// Shared timing for the console's periodic fetches (index.html, servers.html).
//
// every(ms, fn, options) runs fn every ms while the tab is visible and options.when() holds
// (for example: its panel is the one shown). A paused loop sets no timer at all; visibilitychange,
// the kvm-ui-prefs change event and the options.wakeOn document events resume it, at once if a
// run is due. With performance mode on (uiPrefs perfMode, ui_prefs.js) every interval is
// PERF_FACTOR times longer. A run whose fn returns false counts as failed: the next waits are
// doubled, up to MAX_BACKOFF times, until one succeeds. runNow() on the loop runs it at once, due
// or not.
//
// getJson(path, ttl) shares one answer between the modules that ask for the same read-only
// document at page load (/api/auth/me, /api/capabilities, /hub/api/fleet): concurrent calls share
// one request, and an answer is reused for ttl ms. Errors are not cached.
(function (root) {
  "use strict";

  const PERF_FACTOR = 3;
  const MAX_BACKOFF = 4;
  const PREFS_EVENT = "kvm-ui-prefs";

  function createPoll(env) {
    const doc = env.document;
    const win = env.window;
    const setTimer = env.setTimeout;
    const clearTimer = env.clearTimeout;
    const now = env.now || (() => Date.now());
    const fetcher = env.fetch;

    function perfMode() {
      try {
        return win?.uiPrefs?.get?.("perfMode") === true;
      } catch {
        return false;
      }
    }

    function delay(ms) {
      return perfMode() ? ms * PERF_FACTOR : ms;
    }

    // Whether any section of a console panel tab is on screen (not inside a hidden ancestor,
    // such as the console view while the rack is shown). No such section: true.
    function panelShown(name) {
      if (doc.hidden) return false;
      const sections = typeof doc.querySelectorAll === "function"
        ? Array.from(doc.querySelectorAll(`[data-panel-tab="${name}"]`)) : [];
      if (!sections.length) return true;
      return sections.some((section) => !section.hidden &&
        !(typeof section.closest === "function" && section.closest("[hidden]")));
    }

    function every(ms, fn, options = {}) {
      const when = options.when || (() => true);
      let timer = null;
      let last = options.immediate ? -Infinity : now();
      let running = false;
      let stopped = false;
      let failures = 0;

      const ready = () => !stopped && !doc.hidden && when();
      const wait = () => delay(ms) * Math.min(2 ** failures, MAX_BACKOFF);

      function schedule(after) {
        if (timer !== null) clearTimer(timer);
        timer = stopped ? null : setTimer(tick, Math.max(0, after));
      }

      async function tick() {
        timer = null;
        if (!ready()) return;  // paused; a wake event resumes it
        if (running) return schedule(wait());
        running = true;
        last = now();
        let result;
        try {
          result = await fn();
        } catch {
          result = false;
        } finally {
          running = false;
        }
        failures = result === false ? Math.min(failures + 1, 8) : 0;
        if (ready()) schedule(wait());
      }

      // Visible again, its panel opened, or the interval changed: run now if due, else re-time.
      function kick() {
        if (!ready() || running) return;
        schedule(last + wait() - now());
      }

      const wakeOn = ["visibilitychange", ...(options.wakeOn || [])];
      for (const name of wakeOn) doc.addEventListener?.(name, kick);
      win?.addEventListener?.(PREFS_EVENT, kick);
      schedule(options.immediate ? 0 : wait());

      return {
        kick,
        // Run now, due or not (for example: its panel came back on screen). A kick that follows
        // keeps it at once.
        runNow() {
          if (!ready() || running) return;
          last = -Infinity;
          schedule(0);
        },
        stop() {
          stopped = true;
          if (timer !== null) clearTimer(timer);
          timer = null;
          for (const name of wakeOn) doc.removeEventListener?.(name, kick);
          win?.removeEventListener?.(PREFS_EVENT, kick);
        },
        get pending() { return timer !== null; },
      };
    }

    const shared = new Map();
    function getJson(path, ttl = 2000) {
      const hit = shared.get(path);
      if (hit && (hit.pending || now() - hit.at <= ttl)) return hit.promise;
      const entry = { pending: true, at: 0 };
      entry.promise = fetcher(path, { credentials: "same-origin" }).then(async (response) => {
        if (!response.ok) {
          const error = new Error(`HTTP ${response.status}`);
          error.status = response.status;
          throw error;
        }
        return response.json();
      }).then((body) => {
        entry.pending = false;
        entry.at = now();
        return body;
      }, (error) => {
        shared.delete(path);
        throw error;
      });
      shared.set(path, entry);
      return entry.promise;
    }

    return { every, delay, perfMode, panelShown, getJson, PERF_FACTOR };
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { createPoll, PERF_FACTOR, MAX_BACKOFF };
  } else {
    root.kvmPoll = createPoll({
      document: root.document, window: root,
      setTimeout: root.setTimeout.bind(root), clearTimeout: root.clearTimeout.bind(root),
      now: () => Date.now(), fetch: (...args) => root.fetch(...args),
    });
  }
})(typeof window !== "undefined" ? window : globalThis);
