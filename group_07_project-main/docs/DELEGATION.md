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
