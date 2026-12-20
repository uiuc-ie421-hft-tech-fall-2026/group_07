"""DEL04 simulation only. No service hooks, hardware clients or power operations."""
import json
import uuid

from delegation_policy import evaluate_delegation
from delegation_queue import binding, bounded_step, transaction


IDENTIFY = {"type": "identify_led", "arguments": {"duration_seconds": 15}}


class SimulatedLED:
    """Independent fixture state survives a journal client restart."""
    def __init__(self):
        self.calls = []
        self.observations = {}
        self.reads = 0

    def identify(self, step, target, revision, *, lose_reply=False):
        self.calls.append((step, target, revision, 15))
        self.observations[step] = (target, revision, "verified")
        if lose_reply:
            raise TimeoutError("simulated lost reply")

    def observe(self, step):
        self.reads += 1
        return self.observations.get(step)


def _valid(*names):
    return all(isinstance(s, str) and s.strip() and len(s) <= 128 for s in names)


def _record(db, step, event):
    db.execute("INSERT INTO journal(step,event) VALUES (?,?)", (step, event))


def _transition(db, step, result):
    db.execute("UPDATE reservations SET state=? WHERE step=?", (result, step))
    _record(db, step, result)
    return result


class ReservationModel:
    """A single simulated supervisor, with competing clients sharing a file."""
    def __init__(self, path, led):
        self.path = path
        self.led = led
        self.session = uuid.uuid4().hex
        with transaction(path) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if ("reservations" in tables) != ("journal" in tables):
                raise RuntimeError("incomplete reservation journal")
            db.execute("""CREATE TABLE IF NOT EXISTS reservations (
                step TEXT PRIMARY KEY, run TEXT UNIQUE, target TEXT NOT NULL,
                owner TEXT NOT NULL, state TEXT NOT NULL, session TEXT,
                identity TEXT, revision TEXT, role TEXT, created INTEGER, expires INTEGER)""")
            # Only one step per run in this prototype. Completed IDs remain tombstones.
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS active_target ON reservations(target)
                          WHERE state IN ('reserved','unknown','manual')""")
            db.execute("""CREATE TABLE IF NOT EXISTS journal (
                seq INTEGER PRIMARY KEY, step TEXT NOT NULL, event TEXT NOT NULL)""")

    @staticmethod
    def _conflict(db, step, run, target):
        if db.execute("SELECT 1 FROM reservations WHERE step=? OR run=?", (step, run)).fetchone():
            return "duplicate"
        if db.execute("""SELECT 1 FROM reservations WHERE target=?
                         AND state IN ('reserved','unknown','manual')""", (target,)).fetchone():
            return "busy"

    def reserve(self, run, step, grant, context):
        if not _valid(run, step):
            raise ValueError("missing run or step")
        with transaction(self.path) as db:
            proposal = evaluate_delegation(grant, IDENTIFY, context)
            if proposal["decision"] != "propose":
                return proposal["reason"]
            owner, _, _, target, rev, _ = binding(grant)
            conflict = self._conflict(db, step, run, target)
            if conflict:
                return conflict
            result = bounded_step(db, grant, context, IDENTIFY)
            if isinstance(result, str):
                return result
            db.execute("""INSERT INTO reservations
                (step,run,target,owner,state,session,identity,revision,role,created,expires)
                VALUES (?,?,?,?,'reserved',?,?,?,?,?,?)""",
                (step, run, target, owner, self.session, json.dumps(binding(grant)),
                 str(rev), context["actor"]["role"], context["now"], result["expires_at"]))
            _record(db, step, "intent:identify_led:15s")
            return "reserved"

    def dispatch(self, step, current, *, lose_reply=False):
        """Only the original session can use an undispatched reservation."""
        with transaction(self.path) as db:
            row = db.execute("SELECT * FROM reservations WHERE step=?", (step,)).fetchone()
            if not row or row["state"] != "reserved" or row["session"] != self.session:
                return "blocked"
            owner, grant_id, *_ = json.loads(row["identity"])
            fresh = current(owner, grant_id, row["target"])
            if not fresh or not fresh[0] or not isinstance(fresh[1], dict):
                return _transition(db, step, "unavailable_policy")
            grant, context = fresh
            decision = evaluate_delegation(grant, IDENTIFY, context)
            if decision["decision"] != "propose":
                return _transition(db, step, decision["reason"])
            if (json.dumps(binding(grant)) != row["identity"]
                    or context["actor"]["role"] != row["role"]
                    or not isinstance(context.get("pauses"), dict)
                    or type(context["now"]) is not int
                    or not row["created"] <= context["now"] < row["expires"]):
                return _transition(db, step, "stale")
            intent = db.execute("SELECT event FROM journal WHERE step=? ORDER BY seq DESC LIMIT 1",
                                (step,)).fetchone()
            if not intent or intent["event"] != "intent:identify_led:15s":
                raise RuntimeError("missing audit intent")
            # Commit uncertainty before crossing the mock boundary. Even process
            # death before the reply must never make this step dispatchable again.
            _transition(db, step, "unknown")
        try:
            self.led.identify(step, row["target"], int(row["revision"]), lose_reply=lose_reply)
        except TimeoutError:
            return "unknown"
        return self.reconcile(step)

    def reconcile(self, step):
        with transaction(self.path) as db:
            row = db.execute("SELECT * FROM reservations WHERE step=?", (step,)).fetchone()
            if not row or row["state"] != "unknown":
                return "blocked"
            seen = self.led.observe(step)
            if (not isinstance(seen, tuple) or len(seen) != 3
                    or type(seen[1]) is not int or seen[:2] != (row["target"], int(row["revision"]))
                    or seen[2] not in ("verified", "failed")):
                return "unknown"
            return _transition(db, step, seen[2])

    def recover(self):
        """Explicit supervisor restart. Invalidate old pending intents, retain unknowns."""
        with transaction(self.path) as db:
            for row in db.execute("""SELECT step FROM reservations
                                     WHERE state='reserved' AND session<>?""", (self.session,)).fetchall():
                _transition(db, row["step"], "expired")
            return [r["step"] for r in db.execute(
                "SELECT step FROM reservations WHERE state='unknown' ORDER BY step")]

    def cancel(self, step, owner):
        with transaction(self.path) as db:
            row = db.execute("SELECT state FROM reservations WHERE step=? AND owner=?",
                             (step, owner)).fetchone()
            if row and row["state"] == "reserved":
                return _transition(db, step, "cancelled")
            if row and row["state"] == "unknown":
                _record(db, step, "cancel_after_dispatch")
                return "unknown"
            return "blocked"

    def manual(self, step, target, operator, *, takeover=False):
        """Model an already authenticated manual holder on the same target."""
        if not _valid(step, target, operator):
            raise ValueError("invalid manual request")
        with transaction(self.path) as db:
            conflict = self._conflict(db, step, None, target)
            if conflict == "busy" and takeover:
                pending = db.execute("""SELECT step FROM reservations
                                        WHERE target=? AND state='reserved'""", (target,)).fetchone()
                if pending:
                    _transition(db, pending["step"], "taken_over")
                    conflict = None
            if conflict:
                return conflict
            db.execute("""INSERT INTO reservations(step,target,owner,state)
                          VALUES (?,?,?,'manual')""", (step, target, operator))
            _record(db, step, "manual")
            return "manual"

    def release_manual(self, step, operator):
        with transaction(self.path) as db:
            if db.execute("""SELECT 1 FROM reservations
                             WHERE step=? AND owner=? AND state='manual'""", (step, operator)).fetchone():
                return _transition(db, step, "released")
            return "blocked"

    def trace(self, step):
        with transaction(self.path) as db:
            return [r["event"] for r in db.execute(
                "SELECT event FROM journal WHERE step=? ORDER BY seq", (step,))]


def planned_start_review(target, now, window, shutdown):
    """Classify a separate planned-start design. No return value permits execution."""
    if (type(now) is not int or not isinstance(window, dict) or not isinstance(target, dict)
            or not _valid(target.get("uuid"), window.get("job"))
            or type(target.get("revision")) is not int or window.get("target") != target
            or window.get("armed") is not True or window.get("power") != "off"
            or window.get("maintenance") is not False or window.get("operator_active") is not False
            or type(window.get("start")) is not int or type(window.get("end")) is not int
            or not window["start"] <= now < window["end"]):
        return "blocked"
    if (not isinstance(shutdown, dict) or shutdown.get("target") != target
            or shutdown.get("job") != window["job"] or shutdown.get("verified") is not True
            or type(shutdown.get("at")) is not int
            or type(window.get("armed_at")) is not int
            or type(shutdown.get("valid_until")) is not int
            or not window["armed_at"] <= shutdown["at"] <= now < shutdown["valid_until"]):
        return "unverified_shutdown"
    return "owner_review_only"
