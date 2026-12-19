# AG05 recovery evidence · 2026-12-19 UTC

Issue [#66](https://github.com/ShadoHax/ie421fa26/issues/66) checks the hung-host recovery path with a fake BMC, scripted OS probes and a fake clock. No server was reset. The target route and permission fields are bound to the proposal; approval checks them again before dispatch. With multiple configured OS checks, another host must answer at approval time. A failed or unknown peer check does not establish that the hub can reach the network.

| Timeline after a qualified proposal | Result |
|---|---|
| Person declines | Terminal `declined`; zero power calls. |
| Target route, check, access or target existence changes | `not_run`; zero power calls. |
| Other configured OS checks fail or are unknown at approval | `not_run`; zero power calls. |
| Audit window is unreadable or a person acted after proposal | `not_run`; zero power calls. |
| Approval is valid, target check still fails, BMC says on, another host answers and audit is clear | One fake reset; independent OS recheck must pass before `recovered`. |
| Reset does not restore the OS check | `not_recovered`; no automatic retry. |

The existing `DetectionTest` covers unknown probes and incomplete history before a proposal. `ApprovalTest` covers those changes while approval waits, target drift and another host becoming unavailable. The real R13 recovery trial remains open: it needs a configured, independently verified OS check, a reviewed fault and a separately approved device action.
