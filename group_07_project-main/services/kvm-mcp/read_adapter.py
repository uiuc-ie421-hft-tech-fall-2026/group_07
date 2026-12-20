"""Shared, redacting boundary for modeled BMC reads.

PAR03-PAR10 adapters use this module to turn one driver read into a typed
result. The boundary never exposes a generic request forwarder: every read has
a named operation, explicit provenance, and an allowlisted output schema.
"""

from copy import deepcopy
from dataclasses import dataclass
import time

from ipmi import IpmiError


STATUSES = frozenset(("supported", "unsupported", "partial", "denied", "unavailable"))
REASON_CODES = frozenset((
    "policy_denied",
    "bmc_denied",
    "capability_absent",
    "driver_unsupported",
    "transport_timeout",
    "transport_error",
    "malformed_response",
    "malformed_fields",
    "missing_fields",
    "unsupported_format",
))

_DROP = object()
_SCALARS = (str, int, float, bool, type(None))


class ReadFailure(Exception):
    """A classified read failure whose public state is already bounded."""

    def __init__(self, status, reason):
        if status not in STATUSES or status == "supported":
            raise ValueError("a read failure cannot use the supported status")
        if reason not in REASON_CODES:
            raise ValueError(f"unknown read reason {reason!r}")
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class ReadResult:
    """One modeled read. `fields` contains only schema-allowlisted safe values."""

    status: str
    operation: str
    provenance: dict
    observed_at: float
    fields: dict
    reason: str | None = None
    missing: tuple = ()

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"unknown read status {self.status!r}")
        if self.reason is not None and self.reason not in REASON_CODES:
            raise ValueError(f"unknown read reason {self.reason!r}")
        if self.status == "supported" and (self.reason is not None or self.missing):
            raise ValueError("a supported read cannot carry a reason or missing fields")
        if self.status != "supported" and self.reason is None:
            raise ValueError("a non-supported read needs a bounded reason")

    def as_dict(self):
        """JSON-ready result with the same top-level key set in every state."""
        return {
            "status": self.status,
            "operation": self.operation,
            "provenance": deepcopy(self.provenance),
            "observed_at": self.observed_at,
            "fields": deepcopy(self.fields),
            "reason": self.reason,
            "missing": list(self.missing),
        }


def _scrub_value(value, spec, path, type_errors):
    """Copy only the part of `value` described by an allowlist spec.

    Spec language:
    - `True`: one scalar leaf (strings, numbers, booleans or null)
    - `{name: subspec}`: object keys
    - `[subspec]`: a list whose every element uses `subspec`

    Objects are never copied wholesale, so an unexpected nested secret cannot
    pass merely because its parent key is allowlisted.
    """
    if spec is True:
        if isinstance(value, _SCALARS):
            return value
        type_errors.append(path)
        return _DROP
    if isinstance(spec, dict):
        if not isinstance(value, dict):
            type_errors.append(path)
            return _DROP
        output = {}
        for key, subspec in spec.items():
            if key not in value:
                continue
            copied = _scrub_value(value[key], subspec, f"{path}.{key}" if path else key, type_errors)
            if copied is not _DROP:
                output[key] = copied
        return output
    if isinstance(spec, list) and len(spec) == 1:
        if not isinstance(value, list):
            type_errors.append(path)
            return _DROP
        output = []
        for index, item in enumerate(value):
            copied = _scrub_value(item, spec[0], f"{path}.{index}" if path else str(index), type_errors)
            if copied is not _DROP:
                output.append(copied)
        return output
    raise ValueError("allowlist entries must be True, an object spec, or a one-item list spec")


def scrub_fields(payload, allowlist):
    """Return `(safe fields, type-error paths)` for a mapping payload."""
    if not isinstance(allowlist, dict):
        raise ValueError("allowlist must be an object spec")
    type_errors = []
    fields = _scrub_value(payload, allowlist, "", type_errors)
    return ({} if fields is _DROP else fields, type_errors)


def _has_path(fields, dotted):
    current = fields
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current or current[part] is None:
            return False
        current = current[part]
    return True


def _result(status, operation, provenance, observed_at, reason, fields=None, missing=()):
    return ReadResult(status=status, operation=operation, provenance=provenance,
                      observed_at=observed_at, fields=fields or {}, reason=reason, missing=tuple(missing))


def _error_result(error, operation, provenance, observed_at):
    if isinstance(error, ReadFailure):
        return _result(error.status, operation, provenance, observed_at, error.reason)
    if isinstance(error, IpmiError):
        if error.kind == "unsupported":
            return _result("unsupported", operation, provenance, observed_at, "driver_unsupported")
        if error.kind in ("auth", "privilege"):
            return _result("denied", operation, provenance, observed_at, "bmc_denied")
        if error.kind == "timeout":
            return _result("unavailable", operation, provenance, observed_at, "transport_timeout")
        return _result("unavailable", operation, provenance, observed_at, "transport_error")
    if isinstance(error, TimeoutError):
        return _result("unavailable", operation, provenance, observed_at, "transport_timeout")
    if isinstance(error, ValueError):
        return _result("unavailable", operation, provenance, observed_at, "malformed_response")
    return _result("unavailable", operation, provenance, observed_at, "transport_error")


def adapt_read(operation, read, *, server, driver, source, allowlist, required=(),
               permitted=True, supported=True, clock=time.time):
    """Run one read behind policy/capability checks and return a `ReadResult`.

    `permitted=False` and `supported=False` are classified before `read` is
    invoked. Driver exception text is deliberately not copied into the result;
    callers receive only a bounded reason code.
    """
    provenance = {"operation": operation, "server": server, "driver": driver, "source": source}
    if not permitted:
        return _result("denied", operation, provenance, clock(), "policy_denied")
    if not supported:
        return _result("unsupported", operation, provenance, clock(), "capability_absent")
    try:
        payload = read()
    except (ReadFailure, IpmiError, TimeoutError, OSError, ValueError) as error:
        return _error_result(error, operation, provenance, clock())
    if not isinstance(payload, dict):
        return _result("unavailable", operation, provenance, clock(), "malformed_response")

    fields, type_errors = scrub_fields(payload, allowlist)
    missing = [path for path in required if not _has_path(fields, path)]
    if type_errors:
        return _result("partial", operation, provenance, clock(), "malformed_fields", fields)
    if missing:
        return _result("partial", operation, provenance, clock(), "missing_fields", fields, missing)
    return _result("supported", operation, provenance, clock(), None, fields)


POWER_STATE_FIELDS = {"power_state": True}


def convert_power_state(value):
    """Normalize one driver power-state string for the shared read boundary."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("power state was not a non-empty string")
    return {"power_state": value.strip().lower()}


def read_power_state(driver, *, server, driver_family, permitted=True, supported=True, clock=time.time):
    """Example modeled read used as the PAR02 fixture contract baseline."""
    return adapt_read(
        "power_state",
        lambda: convert_power_state(driver.power_state()),
        server=server,
        driver=driver_family,
        source="driver.power_state",
        allowlist=POWER_STATE_FIELDS,
        required=("power_state",),
        permitted=permitted,
        supported=supported,
        clock=clock,
    )
