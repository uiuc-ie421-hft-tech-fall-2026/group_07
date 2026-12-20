# Home page: dashboard and rack layout

The console's home page opens on the **dashboard**: one tile per server with its latest
screen snapshot. The **2D rack** and **3D walk** buttons show the servers where they really
are instead: each rack drawn to scale with its U numbers, each server at its U range in its
real height, with its state and power. The rack layout is stored on the hub and edited by
admins in the browser (2D rack, **Edit layout**).

## Dashboard

One tile per server in `bmc-targets.ini` (`web/dashboard.js`, `web/dashboard.css`). The IP-KVM
console (`@console`) is a connection, not a server, so it never gets a tile; the hub's capture
console stays reachable from the console page. Each tile shows:

- the latest snapshot of the server's screen, how old it is and where it came from (BMC preview,
  the hub's browser console, or the hub's capture). A picture over 10 minutes old, or one kept
  because the newest try failed, is dimmed, with the reason;
- the name, the state badge (the same states and colours as the Servers page), power, the hottest
  sensor and up to three lines of what needs attention.

Click anywhere on the tile, including the picture, to open its card on the Servers page.
**Open console** goes directly to the BMC console (`#console=<name>`). State comes from `/hub/api/fleet` (every 15 s, as
the rest of the page). Snapshots refresh once a minute, and at once whenever the dashboard comes on
screen (page load, back from a console or another view, the tab shown again), only while the
dashboard is on screen and the tab is visible. A round lists what the hub holds, then asks for a new
snapshot of each server whose minute is up, one server at a time; a tile says "Taking a snapshot…"
meanwhile. A server snapped within the minute keeps the frame it has.

Snapshots (`services/kvm-hub/snapshots.py`) only grab an image; they never ask the screen model.
The hub takes the image the way the screen reader does (`ScreenReader.grab`) and asks each server's
BMC at most once a minute, whether the last try worked or not, since X9 BMCs allow few web sessions
(and the preview fails while an iKVM viewer holds the console). Between tries, or when one fails,
it serves the newest frame it already holds, whichever way it was made: its own last snapshot (in
memory only), a screen reading's frame (**Read screen**, including one the rate limit kept from the
model), or the browser console's last shared frame. The console shares a frame every 4 s while it
is open, as soon as it first draws, and once more as it closes, so the picture you just saw is on
the dashboard when you come back. When an X9's preview fails because the console holds its only
iKVM session, the tile says so and shows the newest frame kept.

## Rack views

- **2D rack**: every rack side by side, bottom-aligned and drawn at the same
  pixels per U, so a 12U wall rack looks a third the height of a 42U rack. Each server
  shows its name, a state light (green ok, amber attention, red unreachable or missing,
  grey off or unknown), its height and its power. Hover for the attention list. On a
  narrow screen a **Rack** picker shows one rack at a time.
- **3D walk**: the same racks as cabinets in an aisle, as tall as their U height, with
  every server at its U range. Click a server to see it in the side panel and open it.
  With no layout yet the aisle shows empty racks.
- **Unplaced**: servers that exist but have no rack position. Settings can hide this list.
- **Missing**: servers in the layout that are no longer in `bmc-targets.ini` (renamed or
  removed). They stay in their place, drawn with a red dashed border, until an admin
  moves or removes them, so a rename never loses a position silently.
- The legend counts racks, placed, unplaced and missing servers and the U in use. Only
  machines count: the IP-KVM console entry (`@console`) is a connection, not a server, and is
  never listed as unplaced or needing attention.

Clicking a server opens what fits it: the IP-KVM console (this page's console view) for
the console's machine, otherwise the server's card on the Servers page. The console opens as
`#console=<name>` for a server marked as the console's machine, so it shows that server's BMC video
and uses capture video and the hub's keyboard and mouse for it; the `@console` entry opens `#console`.

## Setting it up (admin)

1. Open the home page, choose **2D RACK**, then **Edit layout**. The editor starts from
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
   cabled to, so the console knows its capture and keyboard belong to that server. Only one
   item can be the console's machine. (The IP-KVM console itself is no longer offered as an
   item to place; a layout that already has it still loads, and an admin can remove it.)
7. **Save layout**. Save stays disabled while there are problems or no changes;
   **Cancel** discards the edit.

Everything works from the keyboard through the form; dragging is optional.

## Roles

| Who | Can |
|---|---|
| viewer, operator | see the dashboard and the layout, and open servers |
| admin | edit and save the layout |

kvm-hub checks the console session on every request (`console_user`), so a viewer's PUT
is refused with 403 whatever the page shows.

## API

Served by kvm-hub with the console's sign-in.

| Method | Path | Notes |
|---|---|---|
| GET | `/hub/api/racks` | `{version, racks[], updated, updated_by, servers[], unplaced[], missing[], console, can_edit, limits}`; `ETag: "racks-<version>"`. Any role. `servers`, `unplaced` and `missing` list `bmc-targets.ini` machines only; `console` is `{"id": "@console", "machine"}`, where `machine` is the server marked `console`, `@console` when that entry is placed, or null. |
| GET | `/hub/api/snapshots` | `{servers[], min_interval_s}`: per server `{server, has_frame, taken_at, age_s, source, kept_by, mime, bytes, sha256, stored, error, error_kind, last_try, next_try_s}`; `kept_by` is `snapshot`, `screen reading` or `browser console`, and `error_kind` is the failure's kind (`busy`: an iKVM viewer holds the X9's console; `no_preview`: the BMC made no preview image at all, usually a sleeping display or a powered-off host). Asks no BMC. Any role. |
| GET | `/hub/api/snapshots/<server>` | The same for one server, after taking a new snapshot if its last try is a minute old. 404 for a server not in `bmc-targets.ini`. Any role. Not audited (read-only, no model). |
| GET | `/hub/api/snapshots/<server>/image` | The newest frame's bytes (PNG or JPEG); 404 when there is none yet. Any role. |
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

The dashboard and the 2D view are plain HTML. Snapshot images are fetched again only when their
`sha256` changes. The 2D view is redrawn only when the layout or a server's state changes. The
3D view (`web/rack_3d.js`, then three.js) is not loaded with the page: `rack.js` imports it
the first time 3D is shown (through `window.kvmLoadRack3d` where `app.js` provides it) and
calls its `init()`, which creates the WebGL context. It
draws a frame only after a change (layout, drag, wheel, resize, selection, held W/A/S/D)
and nothing while the tab is hidden, the console is open or another view is on. Its pixel ratio is
capped at 1.5, geometry and materials are shared, and labels are cached textures.
Performance mode (Settings) turns the 3D view off.

## Settings

The gear at the top right of every page holds per-browser preferences (`web/ui_prefs.js`,
stored in `localStorage` as `kvm-ui-prefs`): the home view (dashboard, 2D rack or 3D aisle),
performance mode (no 3D, no animations, slower polling), the home page (home view, console or
servers) and whether to list unplaced servers. A 2D view saved before the dashboard existed (it
was the default) opens the dashboard once. The logo at the top left returns to the home view.
