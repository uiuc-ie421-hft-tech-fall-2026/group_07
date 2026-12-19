# REL09 release health checklist · 2026-12-19 UTC

Issue [#71](https://github.com/ShadoHax/ie421fa26/issues/71) proposes a narrow post-deploy runbook change. No live command was run. The read-only `startup_state_report.py` fixture distinguishes unit health from boot intent and omits secrets from its JSON output.

| Offline fixture | Core result | Optional and startup result |
|---|---|---|
| Web and hub units active, legacy fan unit absent | Neither core unit is missing. Web response still needs its own HTTPS check. | Missing legacy fan unit is optional. BMC sidecar is `active_disabled`: running now, restart risk. |
| Web unit absent, optional camera absent | `kvm-web.service` appears in `summary.missing_required_units`; core readiness fails. | The absent optional unit does not mask the web failure. |

The runbook checks core units and HTTPS first, then reads the report's required, failed and restart-risk lists. Optional units are interpreted against the installation's configuration. When the BMC sidecar is expected, its loopback `/fans` endpoint reports mode, engagement, fault and sample time. These are sidecar observations, not proof of physical fan response or successful hand-back. A live owner review of the `AGENTS.md` protocol diff and R02 post-deploy observation remain open.
