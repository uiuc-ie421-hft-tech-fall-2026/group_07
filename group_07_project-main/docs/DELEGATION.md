# Local grant previews (DEL02)

In Hub → Hub agent → Delegation preview, select one configured server and
choose sensors, inventory or both. Save and refresh to review the decision
for each task. These are hypothetical scheduled checks with local data only.
Nothing schedules work, invokes a provider, grants chat permissions or operates a device.

GET /hub/api/agent/grants returns only the signed-in owner's rows, with server,
opaque binding, revision and per-task decisions. A missing grant has revision 0.
POST to the same path with a row's exact binding and revision, for example

    {"action":"save","server":"lab","revision":0,"binding":"<from GET>","tasks":["read_sensors"],"expires_at":<unix seconds>}

The browser offers 30 minutes. The API accepts a future expiry within one day.
Only a current admin can create, extend, resume or rebind their own grant.
An operator can narrow an existing personal grant or pause it. Viewers can
inspect their own rows. Each request rechecks the session. A conflicting
revision returns 409. Refresh and inspect changes before submitting again.

To pause, POST only action "pause", server and revision. Pause and playbook
takeover invalidate existing revisions. Takeover pauses all owners on that
target. A different server name or endpoint cannot inherit an existing preview.
Refresh to see changes made elsewhere. Preview results never confer authority.

## Offline diagnostic queue (DEL03)

The queue runs only when called with fixtures. No API, service timer, provider,
device call or export is connected. The grant preview above remains independent.
Live scheduling needs a separate owner decision under R14.

Pass a DEL01 policy grant, stable incident or occurrence ID, naive local start,
IANA display zone and elapsed window in seconds to DiagnosticQueue.enqueue.
Schedule slots use the first occurrence of a repeated time. A missing wall
time records missing_hour without shifting the run. Each alert must reuse its
incident ID until resolved. Duplicate events per target and trigger return
false, even after restart. A new incident needs a new ID.

The SQLite ledger records the binding, event, wall time, zone, UTC start
(inclusive), UTC end (exclusive), simulated cents, status and sample count.
Call consume with a frozen UTC second, a current policy resolver and a local
fixture keyed by target UUID and revision. Each call takes the earliest due
row. The resolver supplies the current grant and DEL01 context for the named
owner, grant and target at that instant. It must supply explicit pause state.
Only read_sensors is eligible. Raw readings never enter the journal.

| Result | Meaning |
| --- | --- |
| queued | Still eligible for consideration at the UTC start |
| missing_hour, missed_window | Invalid wall time or closed window. No catch-up |
| unavailable_policy, uncertain_time, policy_drift | Missing, stale or changed authority |
| paused, task_not_granted, data_consent_withdrawn and other policy refusals | Current evaluator refused. No debit |
| limit_exceeded, spend_exceeded | Insufficient remaining allowance |
| complete, missing_samples | One local attempt recorded with its debit |

The same transaction records the result and the full allowance for a bounded
attempt (one call, one turn, 30 seconds for sensors). This reserves elapsed
time even for missing data. The simulation never waits on a real provider.
Call, turn, change and elapsed totals follow owner, grant ID and target across
revisions. The simulated daily_cents limit defaults to zero and applies to the
owner across targets per UTC day. A stale usage snapshot cannot lower a debit.

Run from the application directory with
`PYTHONPATH=tests python3 -m unittest -v test_delegation_queue`.

## Offline reservation and recovery model (DEL04)

ReservationModel uses the DEL03 SQLite file and a SimulatedLED fixture. It
accepts an explicit DEL01 grant for a 15-second identify step. DEL02 preview
grants cannot authorize that task. Nothing in the hub, scheduler, browser or
device drivers invokes this prototype. The simulation assumes authenticated
manual operators and one active supervisor. The operator fixture and the
policy resolver supply trusted inputs. No public API accepts these assertions.

A single transaction creates a unique run and step, locks the target, records
audit intent and reserves two calls, one turn, one change and 30 seconds.
The prototype supports one step per run. IDs stay consumed after termination.
The full reservation counts against the allowance even for cancellation.
The same target lock covers manual activity. An authorized manual takeover
can cancel a pending step. Only its holder can release a manual reservation.

Before dispatch, resolve the current policy by owner, grant and target. Check
role, scope, expiry, grant and target revisions, pauses, evidence and the
original audit intent. Commit unknown before the one mock call. A crash on
either side of this boundary must never create a retry path. On supervisor
replacement call recover once. Old unused reservations expire. Unknown
steps retain their leases until an observation for that exact step, target
and revision establishes verified or failed. Missing or contradictory
observations leave the operator with an unresolved step. Cancellation after
dispatch records the request and cannot undo or retry the simulated action.

### Concurrency trace

| Fixture | Observed behavior |
| --- | --- |
| Twelve runs on one target | One reservation, eleven busy results, one budget debit |
| Twelve dispatch attempts on the winner | One simulated identify and eleven refusals |
| Crash before mock acceptance | Zero calls, unknown retained through restart, no retry |
| Lost reply, restart, second actor reuses step | One original mock call, duplicates refused, manual lock held until matching observation |
| Audit write refused | No lease, charge or dispatch |
| Role loss, stale grant, owner cancellation or takeover before dispatch | Pending step becomes unusable |

### Independent owner decisions under R14

* Timed identify would require separate opt-in, trusted identity and capability
  checks, a spare-host trial and a reviewed postcondition. No force mode.
* Planned startup has only a review classifier. Require an explicitly armed
  one-use window, a verified shutdown for the same job and target revision
  after arming, valid evidence, confirmed off state, no maintenance lock and
  no recent operator activity. Even a match returns owner_review_only. A
  future separately approved trial must verify power and OS heartbeat within
  five minutes, then stop and alert on uncertainty. No reset or second start.

Run `PYTHONPATH=tests python3 -m unittest -v test_delegation_reservations`.
