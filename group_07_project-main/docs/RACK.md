# Rack layout (physical mode)

The console's home page shows the servers where they really are: each rack drawn to
scale with its U numbers, each server at its U range in its real height, with its state
and power. The layout is stored on the hub and edited by admins in the browser.

## What it shows

- **2D rack** (the default): every rack side by side, bottom-aligned and drawn at the same
  pixels per U, so a 12U wall rack looks a third the height of a 42U rack. Each server
  shows its name, a state light (green ok, amber attention, red unreachable or missing,
  grey off or unknown), its height and its power. Hover for the attention list. On a
  narrow screen a **Rack** picker shows one rack at a time.
- **3D walk**: the same racks as cabinets in an aisle, as tall as their U height, with
  every server at its U range. Click a server to see it in the side panel and open it.
  With no layout yet the aisle shows only the console's machine, as before.
- **Unplaced**: servers that exist but have no rack position. Settings can hide this list.
- **Missing**: servers in the layout that are no longer in `bmc-targets.ini` (renamed or
  removed). They stay in their place, drawn with a red dashed border, until an admin
  moves or removes them, so a rename never loses a position silently.
- The legend counts racks, placed, unplaced and missing servers and the U in use. Only
  machines count: the IP-KVM console entry (`@console`) is a connection, not a server.

Clicking a server opens what fits it: the IP-KVM console (this page's console view) for
the console's machine, otherwise the server's card on the Servers page. The console opens as
`#console=<name>` for a server marked as the console's machine, so it shows that server's BMC video
and uses capture video and the hub's keyboard and mouse for it; the `@console` entry opens `#console`.

## Setting it up (admin)

1. Open the home page, choose **2D rack**, then **Edit layout**. The editor starts from
   the newest saved layout.
2. Each rack has a name and a height in U (1 to 60; 42, 48, 24 and 12 are suggested).
   **+ Add rack** adds one; **Delete** removes one (its servers become unplaced).
3. Place each server: drag it from **Unplaced** onto a rack, or choose it under
   **Place equipment**, pick the rack, its bottom U and its height in U, and press
   **Place**. The range you type is outlined in the rack as you type, green when it fits
   and red when it does not, with the reason (out of the rack, or overlapping what).
4. Add switches, PDUs, patch panels, blanking panels or anything else the same way, with
   a label, so the picture matches the real rack.
5. Click a placed item (or drag it) to move it, change its height, rename it, or remove it.
   Escape clears the selection.
6. Tick **The IP-KVM console shows this server** on the BMC server that the IP-KVM is
   cabled to, so clicking it opens the console. Alternatively place **IP-KVM console**
   itself (**IP-KVM console** under **Connection**, offered while nothing is the console's machine).
   Only one item can be the console's machine.
7. **Save layout**. Save stays disabled while there are problems or no changes;
   **Cancel** discards the edit.

Everything works from the keyboard through the form; dragging is optional.

## Roles

| Who | Can |
|---|---|
| viewer, operator | see the layout and open servers |
| admin | edit and save the layout |

kvm-hub checks the console session on every request (`console_user`), so a viewer's PUT
is refused with 403 whatever the page shows.

## API

Served by kvm-hub with the console's sign-in.

| Method | Path | Notes |
|---|---|---|
| GET | `/hub/api/racks` | `{version, racks[], updated, updated_by, servers[], unplaced[], missing[], console, can_edit, limits}`; `ETag: "racks-<version>"`. Any role. `servers`, `unplaced` and `missing` list `bmc-targets.ini` machines only; `console` is `{"id": "@console", "machine"}`, where `machine` is the server marked `console`, `@console` when that entry is placed, or null. |
| PUT | `/hub/api/racks` | Body `{version, racks[]}` (or the header `If-Match: "racks-<version>"`). Admin. 200 with the GET shape plus `notes[]`; 400 `{error, problems[]}`; 409 `{error, current}` when someone saved since; 428 when no version is given. Audited `rack_layout_save`. |

## Layout format

Stored as `/var/lib/kvm/agent/racks.json` (the hub's state directory), written atomically:

```json
{
 "version": 2,
 "updated": "2026-12-15T22:56:36-0600",
 "updated_by": "alice",
 "racks": [
  {"id": "rack-1", "name": "Rack 1", "height": 42, "items": [
   {"server": "x9-lab", "bottom": 1, "height": 2, "console": true},
   {"kind": "switch", "label": "ToR switch", "bottom": 42, "height": 1}
  ]}
 ]
}
```

- `server` is a `bmc-targets.ini` section name (the stable id) or `@console`, the local
  IP-KVM console's machine. A name that is not a target is kept and reported as missing;
  `@console` is never missing or unplaced. Layouts saved with it keep working.
- `kind` is `switch`, `pdu`, `patch-panel`, `blank` or `other`; `label` is free text (≤ 48).
- `bottom` is the lowest U the item fills (U1 is the bottom of the rack); `height` is in U.
- Limits: at most 16 racks and 240 items; heights 1 to 60 U; names ≤ 48 characters.
  Items must lie inside their rack and must not overlap; a server is placed at most once.
- `id` is assigned by the hub (`rack-N`) and kept across saves.

Each save adds one to `version`; a save naming an older version is refused, so two admins
editing at once cannot overwrite each other. The loser keeps their draft on screen and
can start again from the saved layout. An unreadable `racks.json` shows as an empty layout
with a warning, and the next save replaces it.

## Cost

The 2D view is plain HTML redrawn only when the layout or a server's state changes. The
3D view (`web/rack_3d.js`, then three.js) is not loaded with the page: `rack.js` imports it
the first time 3D is shown (through `window.kvmLoadRack3d` where `app.js` provides it) and
calls its `init()`, which creates the WebGL context. It
draws a frame only after a change (layout, drag, wheel, resize, selection, held W/A/S/D)
and nothing while the tab is hidden, the console is open or 2D is on. Its pixel ratio is
capped at 1.5, geometry and materials are shared, and labels are cached textures.
Performance mode (Settings) keeps the page in 2D.

## Settings

The gear at the top right of every page holds per-browser preferences (`web/ui_prefs.js`,
stored in `localStorage` as `kvm-ui-prefs`): the rack view (2D or 3D), performance mode
(2D only, no animations, slower polling), the home page (rack, console or servers) and
whether to list unplaced servers. The logo at the top left returns to the rack view.
