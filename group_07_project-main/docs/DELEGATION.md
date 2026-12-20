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
