# GUI — Tech Stack & Repo Layout

## Recommendation

**Vite + TypeScript + vanilla DOM (or Preact)** served as static files from the existing mongoose/`kvm-web` or Caddy root.

| Option | Pros | Cons |
|---|---|---|
| Keep one `app.js` | Zero build | Unmaintainable at this feature count |
| **Vite + TS modules** | Incremental, fast, maps cleanly | Need `npm run build` in install |
| React/Next | Ecosystem | Overkill for Pi-hosted static UI; SSR unused |

**Pick:** Vite + TypeScript. Use Preact only if component churn hurts; otherwise lit-html/vanilla is fine.

## Repo layout (proposed)

```
group_05_project-main/
  web/                    # build output OR keep as src during transition
  web-src/                # NEW source
    index.html
    login.html
    styles/
      tokens.css
      base.css
      layout.css
      components/*.css
    src/
      main.ts
      api/client.ts
      api/types.ts
      ws/hid.ts
      ws/telemetry.ts
      ws/agent.ts
      features/
        video/whep.ts
        power/PowerControls.ts
        boot/BootCatalog.ts
        media/VirtualMedia.ts
        bmc/SensorsPanel.ts
        bmc/SelTable.ts
        bmc/SerialTerminal.ts
        cad/FruDiagram.ts
        thermal/ThermalPreview.ts
        agent/TriageCard.ts
        agent/ApprovalModal.ts
        audit/AuditFeed.ts
      pages/
        MachineDashboard.ts
        MachineList.ts
        Settings.ts
        SiteMap.ts          # stretch
      lib/capabilities.ts
      lib/confirm.ts
    public/cad/*.svg
    public/fonts/
  package.json
  vite.config.ts
```

`install.sh` / Makefile: `npm ci && npm run build` → output into `web/`.

## Capability flags

```ts
// GET /api/capabilities
type Capabilities = {
  gpio: boolean;
  bmc: boolean;
  netboot: boolean;
  iscsi: boolean;
  nfs: boolean;
  usb_ncm: boolean;
  thermal_camera: boolean;
  agent: boolean;
  wireguard: boolean;
};
```

UI mounts feature modules only when true.

## Env / config for frontend

- `VITE_WHEP_URL` default `/whep/kvm` or MediaMTX path
- API base `''` (same origin) behind TLS proxy

## Dev workflow

- `vite` dev server proxies `/api`, `/control`, `/ws`, `/whep` to Pi IP
- Document in README: `npm run dev -- --host`
