# Feature 4 — Connectivity, Security & Interface

**Science hook:** Remote recovery is useful only when access and target-changing actions are attributable; see the [datacenter science primer](../../group_05_project-main/docs/datacenter-science.md).

**Proposal goal:** 5G fallback uplink with outbound WireGuard (CGNAT-friendly); authenticated TLS on all interfaces; audit logging of every control action; redesigned per-machine dashboard (live video, power, sensors, boot selection, image catalog, action history).

**Baseline gaps:** Plain HTTP on `:8000`, no login, no audit trail, single-panel UI (`web/index.html`) focused on video + virtual media + one power button. MediaMTX and WHEP are also unauthenticated in the lab setup.

## Sub-plans

| Doc | Scope |
|---|---|
| [01-tls-auth-audit.md](01-tls-auth-audit.md) | TLS, sessions/tokens, RBAC-lite, audit log |
| [02-5g-wireguard.md](02-5g-wireguard.md) | Modem bring-up, WireGuard relay, failover |
| [03-web-dashboard.md](03-web-dashboard.md) | Sketch only → **see [Feature 13 GUI](../13-frontend-gui/)** |

## Success criteria

- [ ] Browser talks HTTPS only; HTTP redirects or disabled
- [ ] Unauthenticated clients cannot HID, power, boot, or upload
- [ ] Every mutating action appends an audit record (who/what/when/result)
- [ ] Site Ethernet failure → 5G + WireGuard still reaches dashboard
- [ ] Dashboard shows video + power/sensors + boot catalog + history in one composition

## Dependencies

- Blocks “production-ready” use of Features 1–3 and 5
- WireGuard needs a small VPS/relay (document as infra dependency)
- UI redesign should land after API shapes for boot/BMC stabilize (iterate with stubs)
