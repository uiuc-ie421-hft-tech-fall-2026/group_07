# Supervised repair-image plan preview

`services/kvm-hub/repair_plan.py` defines the AG07 preview boundary. It is a pure planner: no hub object, driver object, network call, executor, persistence or device command is available to it. The separate AG08 supervisor checks the plan again before invoking the gateway adapter.

## State diagram

```text
inputs collected
      |
      v
preview built ---- missing image/target/approval/capability evidence ----> blocked
      |                                                                    ^
      v                                                                    |
ready ---- target revision, image digest, boot capability or approval drifts
      |
      v
operator reviews exact plan_id
      |
      v
separate approval checkpoint ---- expired/mismatched ----> blocked
      |
      v
AG08 injected gateway with a durable checkpoint before each write
      |
      +--> power answer uncertain --> manual reconciliation; no automatic retry
      |
      +--> recovery label observed --> operator reviews outcome
```

## Typed preview schema

The preview uses `schema: "kvm.repair-image-preview.v1"` and contains:

- `plan_id`: SHA-256 prefix of the canonical target, endpoint revision, image, boot intent and fixed step sequence.
- `server` and `target_revision`: the only target identity the approval may use.
- `image`: name, URL and lowercase SHA-256 digest. The digest must match both the allowlist and approval.
- `boot`: `virtual-media-cdrom`, CD device, EFI flag, non-persistent flag, expected recovery label and timeout.
- `steps`: exactly `mount`, `arm`, `power`, `observe`; unknown, reordered or missing steps block the preview.
- `phases`: typed phase records with the existing tool names, arguments, mutation flag, approval boundary and observable success criterion.
- `impact`: the named impact result recomputed with `plan_impact`; the current fixed plan is control-level and destructive because it includes power.
- `approval`: separate approval ID and expiry; it is never implicit in the preview.
- `approval_boundary`: the exact-plan operator checkpoint plus a separate manual power checkpoint.
- `recovery`: observable criteria and the uncertain-power rule.
- `device_calls`: always zero in the preview.

A blocked preview returns machine-readable `review_reasons` such as `image_drift`, `approval_expired`, `target_changed`, `unrelated_target`, `missing_capability_power`, `unavailable_boot_method` or `unknown_step`. Reasons are additive so one review can show every independent mismatch.

## Manual checkpoint and failure recovery

The operator must compare the exact `plan_id`, server, target revision, image digest, boot intent and expiry before approval. Approval of a name alone is insufficient: changing image bytes under the same name produces a different digest and blocks the preview. Approval expiry is inclusive of the boundary: `expires_at <= now` is expired.

The power step remains destructive even though the preview is read-only. If a later executor loses the power-command answer, it must not retry automatically. Preserve inserted media until independent evidence shows whether the reset reached the BMC, then follow the existing virtual-media rollback rules deliberately. Missing sensor, console or power data never counts as recovery; the expected recovery label must be observed within the recorded timeout.

AG07 does not implement scheduling, execution, grant persistence or live repair. R04/R07 and any production approval remain separate operator gates.

## AG08 supervised trace

The internal RepairRun interface is for a trusted supervisor. There is no new
web endpoint. An authenticated caller must supply current role, independently
reviewed decisions, freshly checked image digest and allowlist, current endpoint
revision and independent console observations. Never accept these from a model.
Use a private, persistent state directory shared across supervisor restarts.

1. Prepare a ready preview and previous boot ID under a unique approval ID.
   Persist the immutable plan ID, target revision, expiry and expected screen.
2. Dispatch once with the fresh request, actor and role, a repair decision and
   a separate reset decision. Both name that actor, plan ID and approval ID.
   Reset has its own unique ID and expiry. Supply hub.repair_executor(hub).
3. The gateway holds its usual server lock and checks the endpoint at each
   write. The journal records mount, one-shot CD boot and reset before sending
   them. Cancellation blocks subsequent writes. An in-flight call can finish.
   Use MED01 cleanup only while control is still held. Never eject after an
   uncertain reset. A lost reply stops as unknown and needs operator review.
4. After a crash reopen the same approval ID. Read status or take over.
   After a journaled power dispatch only observation can establish success.
   A fresh, matching console label, changed boot ID and exact target revision
   within the observation window are required. Wrong evidence or timeout
   stops as unknown. Verified means boot observed, not a repaired operating system.

For live proof obtain separate R04/R07 authorization. Record the release,
operator decisions, before-state, exact device trace, independent boot evidence
and final media state. Verify takeover and uncertain replies with fakes only.
