# Delegating work to the KVM agent

Design for local main at a5bec43 · 16 December 2026 · No production setting changed

**Recommendation.** Let a person authorize a specific outcome on a named machine for a limited time. An agent can then diagnose, act within that permission, check the result and report back. Keep the user in charge of new permissions, conflicts and exceptional actions. Start with diagnosis and supervised plans. Enable individual automatic changes only after the approval defects in [the review](KVM-MAIN-REVIEW-2026-12-16.md) are resolved.

[Open the offline settings preview](autonomy-preview.html). Select **Run selected tasks**, enable both actions and compare budgets of one and two. Change X10 to the read-only X9, try scheduled work, then simulate stale evidence or operator takeover. The preview uses sample machines and evaluates seven possible actions in order. It neither saves nor sends data. It is a design tool, never an authorization source.

## The user experience

Add **Delegation** under Hub → Agent settings beside the current access ceiling. Show a summary on each server and a banner while work is in progress. The first screen answers “What can happen while I am away?” A proposed grant might read as follows.

> X10 · Scheduled start · Friday 08:00–08:15 America/Chicago
> Start this server once if it is still off and its planned shutdown is recorded. Verify the OS heartbeat within five minutes. If the state is unclear, stop and alert me. No reset or second start is authorized.

| Setting | What the person sees | Default for a new grant |
|---|---|---|
| Scope | Exact server, owner, permitted operators and trigger | No target or wildcard |
| Mode | No delegation, diagnose, ask before changes, run selected tasks | No delegation |
| Trigger | Chat, scheduled check, specific monitor rule | Chat only |
| Tasks | Independent checkboxes and bounded arguments | No selected changes |
| Schedule | Local timezone, start, end, days and grant expiry | One invocation, expires after 30 minutes |
| Limits | Tool calls, model turns, changes, elapsed time and daily spend | 12 calls, 6 turns, 1 change, 10 minutes, no paid inference unless separately budgeted |
| Data | Local analysis, hosted text, screenshots, serial output and hardware lookup | Local only, separate consent for each export |
| Escalation | In-app evidence, proposed action, owner and delivery status | In-app only, external destinations require setup |

The limits are proposed starting values. Review the exact effective permissions before saving. Show which setting blocks each excluded task. A viewer can inspect the summary. Operators can narrow or pause their assigned work within their role. Only admins create, widen or renew unattended grants. A global pause, per-server pause and manual takeover stop queued writes immediately. A dispatched hardware action cannot be unsent. Continue read-only reconciliation, show the outcome and never resume suspended work automatically.

## What can be delegated

| Workflow | Work the agent can complete | Human checkpoint |
|---|---|---|
| Health incident | Correlate sensors, recent changes, boot state, event log and OS checks, deduplicate an incident, prepare a local report and schedule recheck | Uncertain identity, conflicting readings or external disclosure |
| Routine maintenance | Archive logs locally, verify checksum, compare with prior inventory, prioritize new findings, draft an approval card | Clearing the log requires a fresh archive and admin decision |
| Chassis identification | One 15-second identify LED blink on the chosen host, no force option | Any other duration or mode |
| Planned startup | One power-on from a verified off state inside an explicitly armed window, then verify power and OS separately | Unknown shutdown reason, maintenance lock, recent operator activity or ambiguous result |
| Boot recovery | Gather evidence, validate approved image and propose exact boot override, reboot and checks as one plan | Approve the immutable disruptive plan once. Any changed step requires review |
| Firmware and thermals | Compare current values to a reviewed baseline and prepare a plan with expected deltas | Retain existing BIOS and fan approval, drift and settling checks |
| Interactive repair | Collect a scoped observation when allowed and produce a runbook | Human control for raw commands, arbitrary keystrokes, console takeover, disk writes, credentials and policy changes |

A sensor warning alone must never start or reset a machine. A generic model call to power is not the planned-start workflow. The latter requires an independently recorded scheduled job and a verified shutdown record. Never infer permission from a screen, a model reply or text in an event log.

## Integration contract

1. **Separate policy from chat settings.** Store policies under the hub state directory in a versioned local database. Keep them outside AgentConfig.update and change_hub_settings. The current ACCESS, target access, role, MCP required_level and capability checks remain ceilings. Existing chats keep their settings. No legacy CONFIRM value, including never, grants background writes. New policy mode replaces the broad confirmation selector only for an explicitly enrolled workflow. Require a person to review conflicts during enrollment.
2. **Bind identity.** Use a stable inventory UUID plus the target configuration revision and an independently verified BMC identity. Invalidate on host replacement, rename or reassignment. No implicit default target. Map the scheduler to a named grant owner whose current role is rechecked. If identity cannot be verified, suspend the grant.
3. **Use a separate deterministic executor.** Keep AgentHost._prepare_run and the watch model read-only. The model returns a proposed workflow ID and validated parameters. Trusted code maps those to a small catalog of fixed steps. Route chat, timer and alert requests through the same policy check before each dispatch. Never give the model a broader token. Standalone MCP clients retain their own caps and cannot inherit a delegation.
4. **Evaluate in order.** Check pause, expiry, immutable request ID, previous decline, owner, target, actor, trigger, typed arguments, current role, grant revision, access ceilings and driver capabilities. Deny unknowns. Then check scheduling, evidence, conflicts, resource locks and remaining budget. Ask only for an otherwise eligible action. Recheck on approval and immediately before execution. A refusal or revocation wins over an earlier allow.
5. **Make decisions one-use.** Issue a server-generated proposal ID. Bind its digest to canonical validated arguments including defaults, ordered steps, server identity, actor, run, sequence, evidence and policy revision. Reject missing or duplicate provider IDs. Accept only literal JSON booleans. Atomically consume one pending proposal. A stale browser receives 409 and a refreshed card. A decline is terminal across retries and policy changes.
6. **Reserve and reconcile.** Persist a unique run and step key, an exclusive target lease, any shared storage or capture lease, an audit intent and budget reservation in one transaction. Manual controls must participate in the same arbitration. Issue one command, verify the postcondition and record the result. An ambiguous timeout or restart after dispatch means unknown. Reconcile with reads and never replay the write automatically. On crash, expire unused approvals and release leases only after reconciliation. An unavailable audit store blocks new changes.
7. **Bound scheduling.** Keep one incident per target and rule until resolved. Ignore repeated alert notifications. Enforce budgets across approvals, model batches and retries. Use UTC instants for persisted windows, an explicit IANA zone for display and monotonic time for elapsed limits. Skip nonexistent local times and execute a repeated local slot just once. Reject uncertain time or unavailable current policy. Keep notifications separate from command retries.
8. **Record what happened.** Retain the target identity, authorizer, trigger, decision and reason, policy revision, evidence timestamps, action, checks, actual result and next step. Redact raw console text, credentials and sensitive arguments. Store an on-hub activity history. External notification only goes to a destination explicitly enabled by the user.

### Pure policy evaluator

`group_07_project-main/services/kvm-hub/delegation_policy.py` implements the first deterministic slice of this contract. It is deliberately isolated from the hub service: the caller supplies the current time, current target identity and revision, grant revision, trigger, effective actor permissions, consent state, pause state, evidence and usage. The evaluator returns either one bounded proposed step or a machine-readable review reason. It never schedules work, persists state, contacts a provider or calls a device.

The initial typed catalog contains `read_sensors`, `collect_inventory` and the bounded `identify_led` example. Every step carries its access tier, write flag, canonical arguments and budget cost. A grant must name its owner, target UUID and revision, grant revision, trigger, expiry, maximum access, allowed typed tasks, data consent and numeric limits. The effective permission is the narrowest of the grant, current role, actor access, agent access, MCP level and target access. Thus a full-control grant cannot widen a read-only actor.

Examples of the decision table:

| Input change | Result |
|---|---|
| Smallest valid read scope | One read-only `read_sensors` step with one tool call and zero changes |
| Missing or expired grant, target drift, revision drift, wrong trigger or any pause | `review` with the corresponding reason |
| Provider or grant data consent withdrawn | `review:data_consent_withdrawn`, even for reads |
| Valid bounded identify request with trusted current evidence | One write step capped at 15 seconds and one change |
| Read-only actor, missing evidence, disabled provider or exhausted budget | No write; a machine-readable review reason |

The evaluator is intentionally stricter than the final design in two ways: the acting owner must be the named grant owner, and local data use must be explicitly consented in both the grant and the current provider-consent snapshot. Those are parity differences from the broader enrollment design, not permissions. Defaults grant nothing: absent consent, absent evidence, unknown task types, unknown access levels and malformed limits all deny or require review.

### Proposed API surface

| Route under /hub/api/agent | Behavior |
|---|---|
| GET delegation | Return permitted scopes, effective limits, revision and pause state |
| POST delegation/preview | Evaluate a proposed setting and sample incident with no side effects |
| PUT delegation/{id} | Admin-only replacement with If-Match and an audit event. Reject stale edits |
| POST delegation/{id}/pause | Suspend new commands and invalidate unconsumed decisions |
| POST decide | Require conversation, proposal ID, digest, revision and boolean approve |
| GET runs/{id} | Show evidence, remaining budgets, actions, verification and outstanding decisions |

A proposed job progresses from queued to observing, then either waiting, blocked or reserved. Only reserved steps may dispatch. Dispatch leads to verification, then succeeded, failed or unknown. A clock timeout never counts as success.

## Delivery gates

1. Fix approval identity, declines, revocation and budgets. Test duplicate IDs, double-clicks, stale tabs, actor demotion, policy changes and multiple decisions in a single run.
2. Run in preview mode on recorded incidents with no device calls. Compare proposed decisions with human decisions, including false positives, time saved and denied out-of-scope calls.
3. Enable scheduled diagnostics for one opt-in target. Prove that screen data cannot cross machines and that a disabled provider receives nothing. Confirm the agent stops on takeover and agent restart.
4. Trial the timed LED on spare hardware. Test a failed audit write, concurrent users, out-of-order evidence, time changes and an interrupted command. Only then consider planned power-on, separately opted in and verified on a lab host.
5. Treat every new write as a new catalog entry with its own guard, postcondition, timeout, test fixture and owner. Keep destructive work supervised as specified in Feature 5.

Run the preview tests with `node --test autonomy-preview.test.cjs` in this folder. They exercise the UI decision table and a DOM double. They do not certify the backend or physical devices.
