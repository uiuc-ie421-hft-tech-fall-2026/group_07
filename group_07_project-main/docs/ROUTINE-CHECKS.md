# Routine checks

The hub agent's unattended routine work (SEMESTER-MVP D3). Once a day it sweeps
every server read-only and keeps a dated report. When a server's BMC event log
is nearly full, it archives the log and proposes clearing it. The clear is the
only change, and it waits for an admin's approval on the Hub page. Code:
`services/kvm-hub/routine.py`. Tests: `make test-routine`, which includes an end
to end run on the fake X9, and `tests/routine_ui.test.cjs` in `make test-frontend`.

No model is involved. The sweep, the proposal and the check after the clear are
fixed rules, so they work with the hosted agent's provider set to off.

## Why these two

- **The daily sweep** gives the hub a dated record of every server, which the
  fleet poller does not keep: it holds only the latest reading. The sweep also
  sees which event-log entries are new since yesterday; the poller shows only
  the last few. It reads power, sensors, chassis faults and the event log, and
  never changes anything, so it is safe to run with nobody watching.
- **Event-log housekeeping**: a Supermicro BMC whose event log (SEL) is full
  stops recording events. The next fault would leave no trace, which is the
  case the evaluation and any diagnosis depend on. Archiving the log is still
  read-only. Clearing it is bounded (one BMC command, the entries are kept on
  the hub first) but cannot be undone on the BMC, so it always waits for a
  person.

## The sweep

`kvm-routine.timer` runs `hub.py routine-sweep` daily at 06:15 hub time (plus
up to 10 minutes; a missed run happens at the next boot). It runs as root, like
kvm-hub, in a sandbox that can write only `/var/lib/kvm/agent` and
`/var/log/kvm`. For every server in `bmc-targets.ini` it calls
`server_overview` and `get_event_log` (the last 100 entries) with read access,
then:

1. **Compares with the last sweep.** Each finding has an id, such as
   `x9-lab:attention:fana` or `x9-lab:sel-full`, and is marked new, ongoing or
   cleared. "FANA is warning" becoming "FANA is critical" stays one finding.
   A server whose BMC does not answer keeps its earlier findings, marked
   unconfirmed, so they neither clear nor come back as new the next day. The
   same applies to a sensor or PCIe finding when the BMC answers but that part of
   the reading fails; parts that are read still clear their own findings. A
   sensor's finding is also kept, unconfirmed, while that sensor gives no
   reading (a stopped fan, a powered-off server) or is missing from the list, and
   clears once it reads ok. A removed or renamed sensor therefore leaves its
   finding behind, unconfirmed. A
   "log is nearly full" finding is also kept, unconfirmed, when the reply says
   nothing about fullness (`sel info` failed, or Redfish answered for IPMI). The
   first sweep of a server takes its event log as the baseline: nothing in it
   counts as new.
2. **Writes a dated report**: `/var/lib/kvm/agent/routine/reports/<UTC time>.json`
   holds every server's readings, its new event-log entries, and the new,
   ongoing and cleared findings. The newest `KEEP_REPORTS` (default 60) are kept.
3. **Files the findings** in `/var/lib/kvm/agent/routine.json` (0600).
4. **Alerts only on something new.** Each new finding adds one line to the Hub
   page's alerts (`alerts.jsonl`), as a fault or a warning. A problem that lasts
   for days is announced once. kvm-monitor also reads `routine.json` and sends
   its event-log findings, and "The daily routine check has stopped" when no
   sweep has finished for 2 days and 6 hours while it is enabled, to the
   webhook or email (`ROUTINE_PATH` in `monitor.conf`; docs/MONITOR.md).
5. **Audits the run**: `routine_sweep` in the hub's BMC audit log
   (`/var/log/kvm/bmc-mcp.jsonl`), and, when kvm-web is running, in the
   console's audit log through `POST /api/audit/internal` (docs/AUTH.md).

| Finding | Severity |
|---|---|
| A server's BMC does not answer | fault |
| A server is powered off | warn |
| Each line of a server's attention list (sensors, chassis faults, PCIe) | fault when it says critical, fatal, fault, failed or bus error; warn otherwise |
| New event-log entries since the last sweep that look critical (critical, non-recoverable, uncorrectable, failure, fault, IERR, machine check, thermal trip, AC lost, predictive), not counting deasserted ones or "non-critical" | fault |
| The event log is `SEL_FULL_PERCENT` full or has overflowed | warn |

Other new entries are listed in the report without a finding.

## The event-log clear

When the log is `SEL_FULL_PERCENT` (default 80) full or has overflowed, the
sweep reads the whole log (up to 500 entries, the most `get_event_log` returns)
and saves it to `/var/lib/kvm/agent/routine/sel/<server>/<UTC time>.json`
(the newest 50 per server are kept). If every entry was saved and
`SEL_CLEAR=propose`, the sweep files a candidate. A longer log is reported, but
no clear is proposed: save it by hand first (`ipmitool sel save`).

kvm-hub checks for candidates every minute and proposes each one once. The
proposal appears on the Hub page as a conversation, "The agent wants to: Clear
the BMC event log of x9-lab", and adds an alert. It goes through the same
approval as the agent's own actions (`AgentHost.open_proposal`), whatever
`CONFIRM` says:

- Clearing the event log needs access `full`, so **only an admin can approve**.
  Operators and viewers get an error.
- The server's `access` in `bmc-targets.ini` must be `full`. For the hub, either
  the hosted agent's `ACCESS` is `full` or an admin explicitly sets
  `ROUTINE_CLEAR_GRANT=1` in `routine.conf`. This grant applies only to an
  approved routine event-log clear; it does not raise chat access. Otherwise
  the hub records a `blocked` session and an alert that says what is missing.
- The hub checks that the sweep's archive is still there and unchanged.

An approval is for exactly what the admin was shown. The proposal records the
sweep archive's digest, a fingerprint of the server's identity in
`bmc-targets.ini` (where the BMC is reached, how and as whom — never the
password), and a fingerprint of the generation of the log the archive came
from. One decision runs the clear at most once: the approval card is spent as
soon as it is decided, and a decision naming another card's id or digest is
refused.

What happens after each decision:

- **Declined:** recorded as `declined`; nothing is sent.
- **No decision within 20 hours:** the proposal expires; nothing is done. A
  proposal still waiting when kvm-hub restarts also expires.
- **Approved:** the hub first rechecks the approval's bindings against current
  evidence. If the server's settings in `bmc-targets.ini` changed since the
  archive (the name may point at another machine now), or the sweep's archive
  is missing or its bytes no longer match the recorded digest, the outcome is
  `not_run` and nothing is cleared. Then the hub reads the log again. If it is
  no longer full, the outcome is `not_needed`. If the BMC does not say how full
  it is, or the hub cannot read the whole
  log, or `ACCESS` or `SEL_CLEAR` changed, the outcome is `not_run`. Otherwise
  it saves the whole log once more (`<UTC time>-pre-clear.json`). If the log
  changed since the archive the approval was based on — an entry arrived,
  left or moved — the approval no longer matches this log: the outcome is
  `not_run`, nothing is cleared, and the changed log stays archived whole so
  no evidence is lost (run the check again to review it fresh). Only when
  every recheck matches does the hub send `clear_event_log`
  (IPMI `sel clear`), audited as `routine:hosted-agent (approved by <user>)`,
  and read the log back. Below `SEL_FULL_PERCENT` the outcome is `done`;
  otherwise `not_cleared`, with an alert. The console's audit log gets a
  `routine_action` record either way.

The hub proposes **once per episode**: while the log stays full, a declined,
expired or blocked proposal is not repeated by later sweeps. An operator can ask
again with **Propose again** on the Servers page
(`POST /hub/api/routine/retry {"server": "x9-lab"}`).

## Settings

`/etc/kvm/routine.conf` (0600). The Servers page writes it when an admin
changes **Run every day**; without the file the defaults apply.

```ini
ENABLED=1            # 0: the timer's runs only record that they were skipped
SEL_FULL_PERCENT=80  # 50-100
SEL_CLEAR=propose    # propose, or off to only archive and report
ROUTINE_CLEAR_GRANT=0 # 1: allow approved routine clears without agent ACCESS=full
KEEP_REPORTS=60      # 7-365
```

The sweep is **on by default**. It only reads, makes a few IPMI calls a day,
and its one change needs an admin's approval. `install.sh` enables the timer,
and so does `scripts/activate_release.sh` the first time a release installs it.
After that the activation never enables it again, so one a person disabled stays
off. To turn it off, untick **Run every day** (an operator can still run a
check by hand), or run `sudo systemctl disable --now kvm-routine.timer`. To run
it at another time, add a drop-in:

```sh
sudo systemctl edit kvm-routine.timer
# [Timer]
# OnCalendar=
# OnCalendar=*-*-* 03:30:00
```

## On the Servers page

The **Daily routine check** card shows the last check's headline (findings, how
many are new), each open finding with new ones marked, the latest proposals and
what came of them (with a link to decide on the Hub page), and a link to the
latest report. Operators get **Run the check now**, which runs a sweep in
kvm-hub and then proposes what it found. Admins get the **Run every day** switch.
When the page is focused on one server (`#server-<name>`), the card lists only
the findings and proposals whose `server` is that one, with its own counts
("2 findings, 1 new on x10."); running the check and the report still cover
every server, and the buttons say so.

## API

All routes need a console sign-in.

| Route | Role | What it does |
|---|---|---|
| `GET /hub/api/routine` | any | Settings, the last run, open findings, candidates, the last 20 proposals, report names |
| `GET /hub/api/routine/reports/<name>` | any | One dated report |
| `GET /hub/api/routine/runs` | any | Evaluation records (below) |
| `POST /hub/api/routine/run` | operator | Run a sweep now (202; 409 if one is running) |
| `POST /hub/api/routine/retry` | operator | Propose again for a server whose log is still full |
| `POST /hub/api/routine/plan` | operator | `{"server", "expected_first_tests"?, "fault_injected_at"?}` for the next proposal |
| `PUT /hub/api/routine/settings` | admin | Change `ENABLED`, `SEL_FULL_PERCENT`, `SEL_CLEAR`, `ROUTINE_CLEAR_GRANT`, `KEEP_REPORTS`; audited |
| `POST /hub/api/agent/decide` | admin, for a clear | The Hub page's Approve/Decline |

On the hub, `sudo systemctl start kvm-routine.service` runs a sweep at once,
and `journalctl -u kvm-routine` shows its one-line result.

## Evaluation records

`/runs` and `hub.py routine-runs` (reading `/var/lib/kvm/agent/routine-actions.json`)
return records that `evaluation/score.py` reads directly, as
docs/HUNG-HOST-RECOVERY.md describes for the recovery playbook. Each has
`fault` `sel_nearly_full`, `agent_first_test` `read_bmc_events` (the sweep reads
the event log), the archive's path and hash as evidence, and `recovered_at` when
the read-back showed the log below `SEL_FULL_PERCENT`. Record the plan
(expected first tests and when the log was filled) before the run. `mode` is
always `hardware`: relabel records from the lab or a fake BMC.

## Not yet seen on hardware

The sweep and the clear have run only against the fake X9 (`tests/fixtures/fake_ipmitool.py`).
On the X9 these are unverified: how long `sel elist last 500` takes, whether
its `sel info` reports `Percent Used` and `Overflow` as the fake does, and that
`sel clear` leaves one "Log area reset/cleared" entry.

## Reviewing recent BMC events (PAR15)

Open **Review BMC events** on the selected server to fetch its recent log.
The BMC monitoring tab uses the same controls with its own named source.
The server panel reads on open or refresh. Monitoring follows its usual poll.
Switching servers discards the old results and invalidates any pending read.

Each response is an independent snapshot, never a claim to have archived
the full log. The device or gateway can return fewer than the 500-row cap.
Within one server and snapshot, overlapping records share an event ID or,
without an ID, a time, message and severity tuple. The timeline shows ten
events per page, newest first, with undated entries last. UTC offsets are
normalized. Unzoned SEL times stay unzoned. Search filters this local copy.

**Export page** saves a JSON array of the current page only. Its only fields are
`time` (normalized timestamp or null), `severity` and `category` (bounded labels).
Raw messages, sensor text, machine names, record IDs and firmware fields stay
out of the download. Acknowledgement state requires explicit firmware support
and a boolean value. The current drivers offer no acknowledgement write.

**Review archived clears** goes to the daily routine check. An export cannot
authorize a clear. The existing approval path rechecks the target, archive
and current log. Even one new record invalidates the earlier clear proposal.
