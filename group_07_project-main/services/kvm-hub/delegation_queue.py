"""Offline DEL03 scheduler. The only diagnostic counts local sensor samples."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import json
import sqlite3
from zoneinfo import ZoneInfo

from delegation_policy import evaluate_delegation


@contextmanager
def transaction(path):
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS debits (
                owner TEXT, grant_id TEXT, target TEXT, day INTEGER,
                tool_calls INTEGER, model_turns INTEGER, changes INTEGER,
                elapsed_seconds INTEGER, cents INTEGER)""")
            yield db


def binding(grant):
    target = grant["target"]
    return (grant["owner"], grant["id"], grant["grant_revision"],
            target["uuid"], target["revision"], grant["trigger"])


def bounded_step(db, grant, context, task, cents=0):
    """Check current policy and persist the full worst-case cost in the caller's transaction."""
    now = context.get("now")
    if type(now) is not int or now < 0:
        return "uncertain_time"
    if type(cents) is not int or cents < 0:
        return "invalid_cost"
    owner, name, _, target, _, _ = binding(grant)
    used = db.execute("""SELECT coalesce(sum(tool_calls),0) AS tool_calls,
        coalesce(sum(model_turns),0) AS model_turns, coalesce(sum(changes),0) AS changes,
        coalesce(sum(elapsed_seconds),0) AS elapsed_seconds FROM debits
        WHERE owner=? AND grant_id=? AND target=?""", (owner, name, target)).fetchone()
    if not isinstance(context.get("pauses"), dict):
        return "unavailable_policy"
    current = context.get("usage", {})
    if not isinstance(current, dict) or any(type(current.get(k, 0)) is not int or
                                            current.get(k, 0) < 0 for k in used.keys()):
        return "invalid_usage"
    usage = {k: max(used[k], current.get(k, 0)) for k in used.keys()}
    decision = evaluate_delegation(grant, task, dict(context, usage=usage))
    if decision["decision"] != "propose":
        return decision["reason"]
    limit = grant["limits"].get("daily_cents", 0)
    day = now // 86400
    spent = db.execute("SELECT coalesce(sum(cents),0) FROM debits WHERE owner=? AND day=?",
                       (owner, day)).fetchone()[0]
    if type(limit) is not int or limit < spent + cents:
        return "spend_exceeded"
    # Preserve a higher observed baseline even when the next snapshot is stale.
    cost = {k: usage[k] - used[k] + v for k, v in decision["step"]["cost"].items()}
    db.execute("INSERT INTO debits VALUES (?,?,?,?,?,?,?,?,?)",
               (owner, name, target, day, cost["tool_calls"], cost["model_turns"],
                cost["changes"], cost["elapsed_seconds"], cents))
    return decision["step"]


class DiagnosticQueue:
    def __init__(self, path):
        self.path = path
        with transaction(path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS diagnostics (
                id INTEGER PRIMARY KEY, target TEXT, trigger TEXT, event TEXT, identity TEXT,
                zone TEXT, local_slot TEXT, opens INTEGER, closes INTEGER, cents INTEGER,
                status TEXT, samples INTEGER, UNIQUE(target, trigger, event))""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_schedule_slot
                ON diagnostics(target, zone, local_slot) WHERE trigger='schedule'""")

    def enqueue(self, grant, event, local, zone, seconds, *, cents=0):
        """One naive local slot. Monitor event IDs must identify incidents across retries."""
        if (not isinstance(local, datetime) or local.tzinfo is not None or local.microsecond
                or type(seconds) is not int or not 0 < seconds <= 86400
                or type(cents) is not int or not 0 <= cents <= 2**63 - 1
                or not isinstance(event, str) or not event or len(event) > 128
                or grant["trigger"] not in ("schedule", "monitor")):
            raise ValueError("invalid diagnostic window or trigger")
        tz = ZoneInfo(zone)
        utc = local.replace(tzinfo=tz, fold=0).astimezone(timezone.utc)
        valid = utc.astimezone(tz).replace(tzinfo=None) == local
        start = int(utc.timestamp()) if valid else None
        end = start + seconds if valid else None
        with transaction(self.path) as db:
            row = db.execute("""INSERT INTO diagnostics
                (target, trigger, event, identity, zone, local_slot, opens, closes, cents, status)
                VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (grant["target"]["uuid"], grant["trigger"], event, json.dumps(binding(grant)),
                 zone, local.isoformat(), start, end, cents, "queued" if valid else "missing_hour"))
            return row.rowcount == 1

    def consume(self, now, current, samples):
        """Consume the oldest due slot. Resolve fresh grant and policy under the lock.

        current(owner, grant_id, target) returns (grant, context) or None.
        samples is a local mapping keyed by (target UUID, target revision).
        """
        if type(now) is not int or now < 0:
            raise ValueError("uncertain time")
        with transaction(self.path) as db:
            row = db.execute("""SELECT * FROM diagnostics WHERE status='queued' AND opens<=?
                                ORDER BY opens,id LIMIT 1""", (now,)).fetchone()
            if row is None:
                return None
            owner, name, _, target, revision, _ = expected = tuple(json.loads(row["identity"]))
            count = None
            if now >= row["closes"]:
                status = "missed_window"
            else:
                fresh = current(owner, name, target)
                if not fresh or not fresh[0] or not isinstance(fresh[1], dict):
                    status = "unavailable_policy"
                elif binding(fresh[0]) != expected:
                    status = "policy_drift"
                elif fresh[1].get("now") != now:
                    status = "uncertain_time"
                else:
                    result = bounded_step(db, *fresh, {"type": "read_sensors"}, row["cents"])
                    if isinstance(result, str):
                        status = result
                    else:
                        readings = samples.get((target, revision))
                        status = "missing_samples" if readings is None else "complete"
                        if readings is not None:
                            count = len(readings)
            db.execute("UPDATE diagnostics SET status=?, samples=? WHERE id=?",
                       (status, count, row["id"]))
            return status

    def ledger(self):
        with transaction(self.path) as db:
            return [dict(r) for r in db.execute("SELECT * FROM diagnostics ORDER BY id")]
