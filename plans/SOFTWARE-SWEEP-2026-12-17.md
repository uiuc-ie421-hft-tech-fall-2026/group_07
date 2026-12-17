# Software sweep and UI branch status — 2026-12-17

Baseline: `main` at `82e4d06`, after the approval, recovery, thermal identity,
multi-BMC console and hardware-profile merges. This was a source/test sweep,
with a read-only release check on the hub. It did not deploy or change a server.

## Checks

- Full `make test` passed in Ubuntu WSL. The frontend portion ran 216 tests,
  all passing. The optional 2 GiB upload and one BMC readiness test were skipped
  in that environment; the latter passed separately with `websockets` 16.1.1.
- S5 failover's isolated network-namespace test passed separately as root
  (six tests total); the ordinary suite skipped it for lack of root.
- Reviewed the new approval binding, recovery evidence, fan-plan identity,
  selected-server BMC console, rack selection and hardware-profile changes
  against their added tests. No new source regression was found in this pass.
- The hub ran `/opt/pikvm-releases/ed33d716f4ad` with `kvm-web`, `kvm-hub`,
  `kvm-bmc-video`, `kvm-bmc` and `kvm-netboot` active. The latest hardware-profile
  and selected-console commit (`82e4d06`) was not deployed at the check time.

## UI work visible in Git

- Merged: one BMC bridge for multiple servers, a named server selector in the
  console, view-only labeling and input blocking, selected-server priority in
  rack/console navigation, buffered video reconnect behavior, hardware info
  panels, and an explanation of the agent's effective approval scope.
- `origin/codex/bmc-reconnect` is one commit ahead of its old base but ten
  commits behind current `main`. Its reconnect overlay and tests have already
  been integrated into `main`; merging that branch unchanged conflicts in
  `web/bmc-console.html` and `tests/frontend/bmc_console.test.cjs` and would
  remove newer multi-server and view-only behavior. Treat it as superseded.
- The other recent UI branches visible on origin (`claude/multi-bmc-console`,
  `claude/hub-settings-ui`, `claude/rack-physical`, `claude/psu-overview`) are
  ancestors of `main`. No newer unmerged UI commit was visible on origin or in
  the local worktrees checked. Unpushed work elsewhere cannot be inferred.

Browser rendering and a live multi-server console session remain separate
acceptance checks; the frontend suite uses DOM doubles, and the hub is one
commit behind current `main`.
