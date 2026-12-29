# Hung host recovery

The hub agent's first fix playbook (SEMESTER-MVP D3). When a server's power is
on but its operating system has stopped answering, the hub proposes a BMC power
reset. A person approves or declines it on the Hub page. After an approved
reset the hub rechecks the server and records whether it recovered. Code:
`services/kvm-hub/recovery.py`. Tests: `make test-recovery`, plus
`RecoveryApiTest` in `make test-hub-gateway`.

No model is involved. Detection, the proposal and the recheck are fixed rules,
so the playbook works with the hosted agent's provider set to off.

## Setup

1. Give each server an OS health check in `/etc/kvm/bmc-targets.ini`. This
   checks the server's own address, not its BMC's:

   ```ini
   [x9-lab]
   host = 192.168.67.10        ; the BMC
   access = control            ; a reset needs control
   os_check = ssh:192.168.1.20 ; ssh:HOST[:PORT], tcp:HOST:PORT or ping:HOST
   recovery_timeout = 600      ; seconds to wait for the check after a reset (60-3600)
   ```

   `ssh` passes only when the server sends an SSH banner, which a panicked or
   hung kernel cannot do. Use it where you can. `tcp` passes as soon as the
   connection opens. `ping` needs `ping` on the hub; a kernel can still answer
   pings after user space has hung, so a ping check misses some hangs.
2. On the Hub page, set the agent's **Access** to `control`. With `read` the
   hub still detects a hang, but it records a `blocked` session and an alert
   instead of a proposal.
3. Optional: in `[hub]`, `os_check_seconds = 15` sets how often the checks
   run. The default is 15 s.
4. Restart `kvm-hub`. It starts checking every server that has an `os_check`.
   Servers without one are never checked and never get a proposal.

## The detection rule

The hub proposes a reset only when all of the following are true:

1. The OS check failed at least 3 times in a row, with at least 45 s from the
   first failure to the latest. A single success starts the count again. A
   check the hub could not make is `check_unknown`, not a failure: the checker
   broke or gave no result, `ping` is missing or could not run, the hub could
   not resolve the name, or it has no route to the network. An unknown check
   neither adds to the count nor resets it, and nothing is decided on it.
2. The BMC answers and reports chassis power **on**. If the power is off, the
   server is off, not hung. If the BMC does not answer, it could not reset the
   server anyway.
3. The hub's audit log shows no power action on that server in the last
   10 minutes. The server may still be booting, or someone may be working on it.
   If the audit log cannot be read, or its last 200 entries do not reach back
   10 minutes, the decision is `power_history_unknown` and nothing is proposed:
   missing history does not show that nobody acted.
4. If several servers have checks, they are not all failing (or unknown) at the
   same time. That usually means the hub's own network is down.

Off, unreachable and recently power-cycled servers, and those with unknown
power history, are read again every 60 s while their check keeps failing.

A frozen or black console picture, a reading of the screen and new BMC events
are recorded as evidence only. They are never a reason to propose. On the X9,
the BMC video that looked broken turned out to be the host's display asleep,
and a sleeping display looks the same as a hung host.

Before it proposes, the hub reads the screen once with `read_screen`
([SCREEN-READING.md](SCREEN-READING.md)) and keeps its state, summary and any
panic reason in the session's `evidence.screen`. The proposal's text says what
the screen showed, for example "The screen reads kernel_panic: …", and notes
that a sleeping display alone is not a sign of a hang. A screen that cannot be
read is recorded as `unavailable`. The cache and rate limit bound the cost; the
screen text itself is not kept in the session.

The hub makes **one proposal per outage**. If the reset is declined, expires
or does not bring the server back, the hub does not propose again until the
check passes once. The hub keeps the open outage in `recovery.json`, so this
holds across a restart. The exception is a proposal still waiting when the hub
restarts: nobody decided it, so once the rule holds again the hub makes a new
one. To ask again sooner, an operator can
`POST /hub/api/agent/recovery/check {"server": "x9-lab"}`. This runs one fresh
check and proposes again if the rule holds.

## Approving

A proposal appears on the Hub page as a `[recovery]` conversation: "The agent
wants to: BMC power reset of x9-lab", with Approve and Decline buttons. It also
adds an alert. Approval works the same way as for the agent's own control
actions:

- Operators and admins can approve; viewers cannot.
- The decision is audited (`agent_approval`).
- `CONFIRM` cannot skip this approval. The reset is destructive, so it always
  waits for a person, even with `CONFIRM=never`.

What happens after each decision:

- **Declined:** the session is recorded as `declined`, and nothing is sent to
  the BMC.
- **No decision within 15 minutes:** the proposal expires, and nothing is
  done. A proposal still waiting when the hub restarts also expires, the same
  way the agent's own approvals do.
- **Approved:** the hub checks once more before acting. If the OS check passes
  again, the outcome is `recovered_without_action`. The outcome is `not_run`,
  and nothing is sent, if `ACCESS` was lowered, the fresh OS check could not be
  made, the check passed at any point while the proposal waited (a later
  failure is a new outage), the power is no longer on, the BMC does not answer,
  or the audit log shows a power action on the server since the proposal (or in
  the last 10 minutes) or cannot be read. The audit log is read last, just
  before the reset. Otherwise it sends `power reset` through the server's
  kvm-mcp driver; the X9 uses IPMI `chassis power reset`. The audit log records this
  as `recovery:hosted-agent (approved by <user>)`.
- **After the reset:** every `os_check_seconds`, the hub reads the power state
  and runs the OS check. It stops at the first pass (`recovered`) or at
  `recovery_timeout` (`not_recovered`, with an alert and the last reading).
  New BMC events since the proposal are saved as `events_after`. The hub never
  retries a reset on its own.

If the hub restarts during the recheck, the session is recorded as
`interrupted`. Its outcome is unknown, so check the server.

## API

All routes need a console sign-in.

| Route | Role | What it does |
|---|---|---|
| `GET /hub/api/agent/recovery` | any | Latest 20 sessions, pending plans, per-server check state, the rule's numbers |
| `GET /hub/api/agent/recovery/runs` | any | Read-only evaluation records (below) |
| `POST /hub/api/agent/recovery/plan` | operator | `{"server", "expected_first_tests"?, "fault_injected_at"?}` for the next proposal; audited |
| `POST /hub/api/agent/recovery/check` | operator | Check one server now and propose if the rule holds |
| `POST /hub/api/agent/decide` | operator | The Hub page's Approve/Decline (`{"conversation", "proposal", "digest", "approve"}`, from the conversation's `awaiting`; 409 if that card is no longer waiting) |

Sessions are saved in `/var/lib/kvm/agent/recovery.json` (0600; the last 100).
To print the evaluation records on the hub without the API, run
`sudo /var/lib/kvm/hub-venv/bin/python3 /opt/pikvm/services/kvm-hub/hub.py recovery-runs`.

## Evaluation records

`/runs` and `hub.py recovery-runs` return a file that `evaluation/score.py`
reads directly:

- `runs`: complete records, in the shape of `evaluation/example.json`.
- `incomplete`: everything else, each with its reasons: no injection time, no
  reviewed first tests, declined, expired, or not recovered. The scorer counts
  and lists these runs; it never drops them silently.

Besides the required fields, each record carries `fault` (`hung_os`),
`detected_at`, `approval`, `approved_by`, `approved_at`, `action`, `action_at`,
`outcome` and `recovery_criterion`. The scorer turns the times into detection,
approval, action and verification intervals (`intervals_s`).

`agent_first_test` is the first test the triage rules (`agent/triage.py`)
chose from the readings at detection. Usually that is `check_power_state`, but
a flagged BMC sensor changes it.

`recovered_at` is when the OS check first passed. That is the recovery
criterion, so declare it before the run. `mode` is always `hardware`. Review
every record before scoring, and drop or relabel any that came from the lab or
a fake BMC.

## Running the M8 hung-OS fault (T12, fault 1)

Only run this on a target the team has agreed may be crashed. Do not reset the
Debian X9 just to fill in the table (`docs/eval-methodology.md`).

1. Before the run:
   - Configure `os_check` (ssh) and `access = control` for the target.
   - Set the agent's Access to `control`.
   - Confirm that `GET /hub/api/agent/recovery` shows the check passing.
   - Decide the recovery criterion: "`os_check` passes again".
2. Before injecting, write the reviewed acceptable first tests:
   `POST /hub/api/agent/recovery/plan {"server": "x9-lab", "expected_first_tests": ["check_power_state", "read_bmc_events"]}`
   (or whatever the team agrees on).
3. Inject the fault on the target with `echo c | sudo tee /proc/sysrq-trigger`.
4. Record the injection time straight away, with
   `{"server": "x9-lab", "fault_injected_at": "now"}` on the same route, or
   with an exact UTC time (`YYYY-MM-DDTHH:MM:SSZ`). If you give an exact time
   after the proposal has already appeared, it is attached to that proposal and
   marked as recorded late.
5. Within about a minute, the hub proposes the reset. Note the first suggested
   test on the session, then approve on the Hub page.
6. Wait for `recovered` or `not_recovered`. Then save the scorer input and
   score it:

   ```sh
   curl -b "<session cookie>" https://<hub>/hub/api/agent/recovery/runs > runs.json
   python3 evaluation/score.py runs.json --output report.json
   ```

   Keep `runs.json`, `report.json`, the audit lines and the console evidence.

A run that does not recover stays in `incomplete` with its reason. Do not edit
it into `runs`.

## What has not been verified

Everything above has been tested only against fakes: a fake hub and checker,
and the fake ipmitool X9 in the gateway test. Still to check on hardware:

- the X9's IPMI reset of a panicked kernel;
- that the SSH check fails during a panic and passes after the reboot;
- the time from detection to proposal on the live hub;
- that the Hub page shows the proposal and the alert.

## The CMOS-clear proposal boundary (PIN03)

`GET /hub/api/agent/playbook/cmos-proposal` (operator+) answers an inert proposal — evidence
and wording, never a decision. The exact manual boundary:

- the proposal exists only while the rack layout assigns the console's pins to the same machine
  being diagnosed (`unmapped` denial otherwise, naming whichever machine the pins actually reach),
  and the selected BMC reports chassis power **off** in a fresh read (`power_not_off`,
  `power_unknown` denials otherwise — power is never assumed);
- it carries the server alias, the controller machine, the endpoint mapping revision, the layout
  version, the power sample time, the reason and the expected manual recovery (lost firmware
  settings, clock, boot order, slower first boot);
- it holds no confirmation material of any kind and writes nothing to the saved playbook state —
  there is no token to replay, leak or go stale, and every reload re-reads the evidence, so a
  changed target, mapping revision or layout produces a different answer on the very next call;
- the review link in the playbook panel only opens the existing admin confirmation flow on the
  console page with the machine selected; the attended-only actuation boundary there (admin role,
  confirmed action, hub pins interlock) is unchanged, and the browser flow performs zero POSTs.

Attended-only proof for T5/T11 stays manual: the offline evidence covers the proposal's binding
and inertness, not a real clear on these boards — see W08 before any T5 work.
