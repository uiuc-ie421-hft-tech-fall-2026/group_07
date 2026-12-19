# AG01 · One-server playbook target contract

**Design only · 19 December 2026 UTC.** The live `Playbook` still accepts no
server in `preview` or `start`. `DiagnosticRun.run` already requires a configured
server. This contract is the proposed additive boundary for AG02; the examples
in [the fixture](AG01-PLAYBOOK-TARGET-CASES-2026-12-19.json) are synthetic and
have not been accepted by live handlers.

## Target reference

`target` contains `server` (the configured BMC section), `inventory_id` (the
explicitly linked rescue machine ID or `null`), and an opaque
`endpoint_revision`. The revision is derived from the selected server's
non-secret connection fields and access policy at preview time. It must change
when the selected BMC endpoint or permission changes; it must not contain or
serialize credentials. A server alias alone is insufficient after config
replacement. `inventory_id` may be absent on a legacy BMC-only target; in that
case the playbook cannot claim that hub-local or OS evidence belongs to it.

The preview returns a target reference and a test recommendation. Start echoes
`server`, `endpoint_revision`, and `expected_test`; the hub revalidates the
target, revision and actor's target read permission before any BMC call. A
fresh read-only observation is still required to compare `expected_test` with
the current recommendation; that comparison happens before the first test,
follow-up, verification or mutation.
The durable session stores the validated target reference, evidence scope and
actor. Follow-up and outcome checks use the stored target and reject a caller's
different server or stale revision. A missing or changed endpoint invalidates
the old preview or session; it never selects another target by list position.

## Route contract

| Route | Additive request | Proposed response or rejection |
| --- | --- | --- |
| `GET /hub/api/agent/playbook/preview` | `?server=<configured alias>`; omission allowed only with exactly one eligible target | Recommendation plus `target`, `evidence_scope` and `expected_test`. Zero or multiple eligible targets without a choice return 409 `select_target`; an unknown alias returns 404 `target_missing`. No session or BMC mutation. |
| `POST /hub/api/agent/playbook` | Existing `expected_test`, plus `server` and `endpoint_revision` from preview. Omission remains compatible only with exactly one eligible target and no endpoint drift. | `session.target` and first result are bound to the selected server. Endpoint drift returns 409 `preview_stale` with zero BMC calls. Test drift also returns 409 `preview_stale`; because freshness cannot be known from a stale identifier alone, the hub may make the same read-only observation as a preview before rejecting, but never runs the test, follow-up, verification or a mutation. |
| `POST /hub/api/agent/playbook/continue` | Existing `id`, `expected_test`; optional echoed `server` and `endpoint_revision` must match the session if supplied. | Use the stored target. Changed or removed endpoint returns 409 `target_changed`; no fallback. |
| `POST /hub/api/agent/playbook/verify` | Existing `id`; optional target echo follows the same rule. | Re-read the original evidence source on the original target or report an inconclusive result. |

The hub's `GET /api/agent/observation` reports local power and LED readings
with scope `hub-console-unlinked`. The selected BMC's sensor, event and power
readings have scope `selected-bmc`. A verified physical link may add an
explicit mapping revision later; without it, local LED state cannot establish
the selected server's power state. Neither a selected BMC alias nor an
`inventory_id` alone proves that physical link.

## Legacy behavior and implementation boundary

Today `Playbook._observe` enriches local observations only when there is one
configured BMC; `start` stores no target reference, and a later follow-up can
infer a target from the current target list when the first result had no
server. The 11 existing `PlaybookTest` cases passed before this design. AG02
must replace that inference at the final read boundary and extend the route
tests with the fixture's zero, one, two, drift and absent-link cases. Existing
single-target clients may omit new fields only while their selected endpoint
is unambiguous and unchanged. No playbook handler or production setting was
changed by AG01.
