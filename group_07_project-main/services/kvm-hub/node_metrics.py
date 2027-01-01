"""Opt-in Prometheus node_exporter polling for OS-level server vitals.

Each server section in bmc-targets.ini may set `metrics_url` (for example
`http://192.168.1.20:9100/metrics`). When configured, kvm-hub polls that URL
periodically using only the Python standard library and merges the latest
observed OS metrics (`usage`, `os_name`, `uptime_s`) into `/hub/api/fleet`.

Security and honesty rules:
- URLs come strictly from operator-controlled bmc-targets.ini (validated in
  targets.py: http/https only, no credentials, no query string or fragment).
- HTTP redirects are refused so a target cannot redirect the hub elsewhere.
- Responses are size-bounded and read with a strict timeout.
- CPU busy percentage requires two consecutive samples; the first sample and
  counter resets report None rather than fabricating 0%.
- Failed or expired scrapes set `stale: true` and a short sanitized `error`.
"""

import math
import re
import threading
import time
import urllib.error
import urllib.request

DEFAULT_INTERVAL_S = 30
MIN_INTERVAL_S = 5
MAX_INTERVAL_S = 3600
DEFAULT_TIMEOUT_S = 5
MIN_TIMEOUT_S = 1
MAX_TIMEOUT_S = 30
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MIN_STALE_S = 60
MAX_TEXT_LEN = 128

WANTED_METRICS = frozenset({
    "node_cpu_seconds_total",
    "node_memory_MemTotal_bytes",
    "node_memory_MemAvailable_bytes",
    "node_filesystem_size_bytes",
    "node_filesystem_avail_bytes",
    "node_os_info",
    "node_uname_info",
    "node_time_seconds",
    "node_boot_time_seconds",
})

PSEUDO_FSTYPES = frozenset({
    "autofs",
    "binfmt_misc",
    "bpf",
    "cgroup",
    "cgroup2",
    "configfs",
    "debugfs",
    "devpts",
    "devtmpfs",
    "efivarfs",
    "fusectl",
    "hugetlbfs",
    "mqueue",
    "nsfs",
    "overlay",
    "proc",
    "pstore",
    "ramfs",
    "rpc_pipefs",
    "securityfs",
    "squashfs",
    "sysfs",
    "tracefs",
    "tmpfs",
})

# Both patterns must stay linear on any input: the exporter is not trusted, and a match that backtracks
# holds the GIL, which stops the whole hub. In the label block a quoted value (which may hold "}") and
# the text between values start with different characters, so there is only one way to read a line.
_SAMPLE_RE = re.compile(
    r"^([A-Za-z_:][A-Za-z0-9_:]*)"
    r'(?:\{([^}"]*(?:"[^"\\]*(?:\\.[^"\\]*)*"[^}"]*)*)\})?'
    r"[ \t]+"
    r"([^\s]+)"
    r"(?:[ \t]+[^\s]+)?$"
)
# A name is consumed whether or not a value follows, and an unterminated value still matches (with no
# closing quote), so findall never rescans the same text from the next character.
_LABEL_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)(?:\s*=\s*"([^"\\]*(?:\\.[^"\\]*)*)("?))?')


class MetricsError(Exception):
    """Raised when a metrics scrape fails or returns an invalid payload."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirects are not followed", headers, fp)


def _clamp_int(raw, default, low, high):
    text = str(raw if raw is not None else "").strip()
    if not text:
        return default
    try:
        value = int(text)
    except ValueError:
        return default
    return max(low, min(high, value))


def _unescape_label(raw):
    out = []
    i = 0
    length = len(raw)
    while i < length:
        ch = raw[i]
        if ch == "\\" and i + 1 < length:
            nxt = raw[i + 1]
            if nxt == "n":
                out.append("\n")
            elif nxt == '"':
                out.append('"')
            elif nxt == "\\":
                out.append("\\")
            else:
                out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _clean_text(value):
    if not isinstance(value, str):
        return None
    cleaned = "".join(ch if 0x20 <= ord(ch) != 0x7F else " " for ch in value).strip()
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return None
    return cleaned[:MAX_TEXT_LEN]


def _sanitize_error(error):
    if isinstance(error, MetricsError):
        return _clean_text(str(error)) or "metrics scrape failed"
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, urllib.error.URLError):
        reason = error.reason
        if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
            return "timed out"
        return _clean_text(str(reason)) or "unreachable"
    if isinstance(error, TimeoutError):
        return "timed out"
    return _clean_text(f"{type(error).__name__}: {error}") or "metrics scrape failed"


def fetch_metrics(url, timeout_s=DEFAULT_TIMEOUT_S, max_bytes=MAX_RESPONSE_BYTES):
    """Fetch a single Prometheus exposition payload without following redirects."""
    opener = urllib.request.build_opener(_NoRedirectHandler())
    request = urllib.request.Request(
        url,
        headers={"Accept": "text/plain; version=0.0.4, text/plain; q=0.5"},
        method="GET",
    )
    try:
        with opener.open(request, timeout=timeout_s) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise MetricsError(f"HTTP {status}")
            body = response.read(max_bytes + 1)
    except urllib.error.HTTPError as error:
        if 300 <= error.code < 400:
            raise MetricsError(f"HTTP {error.code} redirect refused") from None
        raise MetricsError(f"HTTP {error.code}") from None
    if len(body) > max_bytes:
        raise MetricsError("metrics response exceeds size limit")
    return body.decode("utf-8", errors="replace")


def parse_exposition(text):
    """Parse the subset of Prometheus text exposition metrics used for vitals."""
    series = {name: [] for name in WANTED_METRICS}
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _SAMPLE_RE.match(line)
        if not match:
            continue
        name, label_text, value_text = match.groups()
        if name not in series:
            continue
        try:
            value = float(value_text)
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        labels = {}
        if label_text:
            for key, raw_val, closed in _LABEL_RE.findall(label_text):
                if closed:
                    labels[key] = _unescape_label(raw_val)
        series[name].append((labels, value))
    return series


def _single_value(rows):
    if not rows:
        return None
    value = rows[0][1]
    return value if math.isfinite(value) else None


def _select_root_fs(size_rows, avail_rows):
    sizes = {}
    avails = {}
    for labels, value in size_rows:
        if labels.get("mountpoint") != "/" or value <= 0:
            continue
        fstype = labels.get("fstype", "")
        if fstype in PSEUDO_FSTYPES:
            continue
        key = (labels.get("device", ""), fstype)
        sizes[key] = value
    for labels, value in avail_rows:
        if labels.get("mountpoint") != "/" or value < 0:
            continue
        fstype = labels.get("fstype", "")
        if fstype in PSEUDO_FSTYPES:
            continue
        key = (labels.get("device", ""), fstype)
        avails[key] = value
    common = [key for key in sizes if key in avails]
    if not common:
        return None
    non_rootfs = [key for key in common if key[0] != "rootfs" and key[1] != "rootfs"]
    chosen = sorted(non_rootfs or common)[0]
    total = sizes[chosen]
    avail = avails[chosen]
    if avail > total:
        return None
    return {"used_bytes": int(round(total - avail)), "total_bytes": int(round(total)), "mountpoint": "/"}


def _select_os_name(os_rows, uname_rows):
    for labels, _ in os_rows:
        pretty = _clean_text(labels.get("pretty_name"))
        if pretty:
            return pretty
        name = _clean_text(labels.get("name"))
        version = _clean_text(labels.get("version_id")) or _clean_text(labels.get("version"))
        if name:
            return _clean_text(f"{name} {version}" if version else name)
    for labels, _ in uname_rows:
        sysname = _clean_text(labels.get("sysname"))
        release = _clean_text(labels.get("release"))
        if sysname:
            return _clean_text(f"{sysname} {release}" if release else sysname)
    return None


def extract_sample(parsed, prev_cpu=None, now_s=None):
    """Turn parsed exposition rows into a fleet-ready vitals payload plus next CPU state."""
    cpu_rows = parsed.get("node_cpu_seconds_total") or []
    cpu_metric = None
    next_cpu = None
    if cpu_rows:
        total = 0.0
        idle = 0.0
        for labels, value in cpu_rows:
            if value < 0:
                continue
            total += value
            if labels.get("mode") == "idle":
                idle += value
        if total > 0:
            next_cpu = {"total": total, "idle": idle}
            if prev_cpu and total > prev_cpu["total"] and idle >= prev_cpu["idle"]:
                delta_total = total - prev_cpu["total"]
                delta_idle = idle - prev_cpu["idle"]
                if delta_total > 0 and delta_idle <= delta_total:
                    busy = (1.0 - (delta_idle / delta_total)) * 100.0
                    cpu_metric = {"percent": round(max(0.0, min(100.0, busy)), 1)}

    mem_total = _single_value(parsed.get("node_memory_MemTotal_bytes") or [])
    mem_avail = _single_value(parsed.get("node_memory_MemAvailable_bytes") or [])
    memory_metric = None
    if mem_total is not None and mem_avail is not None and mem_total > 0 and 0 <= mem_avail <= mem_total:
        memory_metric = {
            "used_bytes": int(round(mem_total - mem_avail)),
            "total_bytes": int(round(mem_total)),
        }

    storage_metric = _select_root_fs(
        parsed.get("node_filesystem_size_bytes") or [],
        parsed.get("node_filesystem_avail_bytes") or [],
    )
    os_name = _select_os_name(parsed.get("node_os_info") or [], parsed.get("node_uname_info") or [])

    node_time = _single_value(parsed.get("node_time_seconds") or [])
    boot_time = _single_value(parsed.get("node_boot_time_seconds") or [])
    uptime_s = None
    if boot_time is not None and boot_time > 0:
        reference = node_time if node_time is not None and node_time >= boot_time else now_s
        if reference is not None and reference >= boot_time:
            uptime_s = int(round(reference - boot_time))

    return (
        {
            "cpu": cpu_metric,
            "memory": memory_metric,
            "storage": storage_metric,
            "os_name": os_name,
            "uptime_s": uptime_s,
        },
        next_cpu,
    )


class NodeMetrics:
    """Periodic poller for targets configured with `metrics_url`."""

    def __init__(self, hub, fetcher=None, clock=time.time, recorder=None):
        self.hub = hub
        self.clock = clock
        self._recorder = recorder
        hub_cfg = (hub.config or {}).get("hub") or {}
        self.interval_s = _clamp_int(hub_cfg.get("metrics_seconds"), DEFAULT_INTERVAL_S, MIN_INTERVAL_S, MAX_INTERVAL_S)
        self.timeout_s = _clamp_int(hub_cfg.get("metrics_timeout_s"), DEFAULT_TIMEOUT_S, MIN_TIMEOUT_S, MAX_TIMEOUT_S)
        self.stale_after_s = max(MIN_STALE_S, self.interval_s * 3)
        self._fetcher = fetcher or (lambda url: fetch_metrics(url, timeout_s=self.timeout_s))
        self._lock = threading.Lock()
        self._prev_cpu = {}
        self._samples = {}
        self._stop = threading.Event()
        self._wake = threading.Event()

    def configured_targets(self):
        return {
            name: target["metrics_url"]
            for name, target in self.hub.targets.items()
            if target.get("metrics_url")
        }

    def poll_one(self, name, url=None):
        target_url = url or (self.hub.targets.get(name) or {}).get("metrics_url")
        if not target_url:
            return None
        now_s = self.clock()
        try:
            body = self._fetcher(target_url)
            parsed = parse_exposition(body)
            with self._lock:
                prev_cpu = self._prev_cpu.get(name)
            sample, next_cpu = extract_sample(parsed, prev_cpu=prev_cpu, now_s=now_s)
        except Exception as error:
            reason = _sanitize_error(error)
            with self._lock:
                existing = dict(self._samples.get(name) or {})
                existing.update(error=reason, last_attempt=now_s)
                existing.setdefault("observed_at", None)
                self._samples[name] = existing
                return dict(existing)
        record = {
            "cpu": sample["cpu"],
            "memory": sample["memory"],
            "storage": sample["storage"],
            "os_name": sample["os_name"],
            "uptime_s": sample["uptime_s"],
            "observed_at": now_s,
            "last_attempt": now_s,
            "error": None,
        }
        with self._lock:
            if next_cpu is not None:
                self._prev_cpu[name] = next_cpu
            self._samples[name] = record
        if self._recorder is not None:
            try:
                self._recorder(name, {"cpu": sample["cpu"], "memory": sample["memory"],
                                      "storage": sample["storage"]}, now_s)
            except Exception:
                pass  # history recording must never break the scrape loop
        return dict(record)

    def refresh(self, names=None, wait=True):
        targets = self.configured_targets()
        selected = [name for name in (names or sorted(targets)) if name in targets]
        threads = [
            threading.Thread(target=self.poll_one, args=(name, targets[name]), daemon=True)
            for name in selected
        ]
        for thread in threads:
            thread.start()
        if wait and threads:
            deadline = time.monotonic() + self.timeout_s + 5
            for thread in threads:
                thread.join(max(0.1, deadline - time.monotonic()))
        return selected

    def snapshot(self, name):
        """Return fleet merge dict for `name`, or None if `metrics_url` is unset."""
        if not (self.hub.targets.get(name) or {}).get("metrics_url"):
            return None
        with self._lock:
            record = dict(self._samples.get(name) or {})
        now_s = self.clock()
        if not record:
            return {
                "usage": {
                    "source": "node_exporter",
                    "observed_at": None,
                    "stale": True,
                    "error": "waiting for first scrape",
                }
            }
        observed = record.get("observed_at")
        age_s = None if observed is None else now_s - observed
        stale = bool(
            record.get("error")
            or observed is None
            or age_s < -30
            or age_s > self.stale_after_s
        )
        usage = {
            "source": "node_exporter",
            "observed_at": observed,
            "stale": stale,
            "error": record.get("error"),
        }
        for key in ("cpu", "memory", "storage", "uptime_s"):
            if record.get(key) is not None:
                usage[key] = record[key]
        out = {"usage": usage}
        if record.get("os_name"):
            out["os_name"] = record["os_name"]
        if record.get("uptime_s") is not None:
            out["uptime_s"] = record["uptime_s"]
        return out

    def poll_forever(self):
        while not self._stop.is_set():
            if self.configured_targets():
                self.refresh(wait=True)
            self._wake.wait(self.interval_s)
            self._wake.clear()

    def stop(self):
        self._stop.set()
        self._wake.set()
