# Thermal camera (S4)

A thermal camera aimed at the open server gives heat evidence that does not depend on the BMC: a hot VRM, one warm DIMM, or a dead fan's shadow, even when the BMC has no sensor there or no Redfish at all (the X9). The hub shows a false-colour preview in the console, reports the temperatures of named regions, raises monitor alerts when a region gets too hot, saves snapshots, and lets the agent read it.

**No camera has been chosen or bought yet.** Everything below runs and is tested against a simulated camera (`SOURCE=fake`). The one real-camera backend (`SOURCE=uvc`) was written from public notes and has **never run against a camera**: see "What is unverified".

The camera only looks. Nothing in this feature talks to a BMC or a server; its service has no network access beyond loopback.

## Names

The hub's fan tuning already uses "thermal" (`thermal_tuning.py`, `/hub/api/thermal/...`, kvm-bmc's `thermal-policy`). Everything here is called **thermal camera**: `kvm-thermal-camera`, `/api/thermal-camera/*`, `read_thermal_camera`, `/etc/kvm/thermal-camera.conf`. The plan's `/api/thermal/stream` and `/api/thermal/snapshot` became the routes below (plans/API-CATALOG.md).

## How it fits together

```
camera (USB) ──ffmpeg──► kvm-thermal-camera ◄──loopback :8005── kvm-web ◄── Caddy ◄── browser
                         (Python sidecar)                        /api/thermal-camera/*
                                ▲                                     ▲
                    kvm-mcp read_thermal_camera            kvm-monitor (monitor token)
```

- **`services/kvm-thermal-camera/`** is a small Python sidecar, like kvm-bmc. It reads frames at `FPS`, keeps the latest temperature grid and its statistics, renders the false-colour PNG when someone asks, and saves snapshots. It binds `127.0.0.1:8005` only.
- **kvm-web** (`src/thermal_camera.cpp`) proxies `/api/thermal-camera/*` to it with a bounded answer (240 000 bytes) and timeout, after its usual session and role checks. It records each snapshot in the audit log, and says `thermal_camera: true` in `/api/capabilities` when the config file has `ENABLED=1`.
- **kvm-monitor** reads `/api/thermal-camera/reading` with its read-only token when the capability is on, and turns regions over their thresholds into alerts.
- **kvm-mcp** has a read-level tool, `read_thermal_camera`, which the hosted agent and `/mcp` clients get with the BMC tools.
- **The console** has a Thermal tab, shown only when the camera is on.

### Why a sidecar, and why behind kvm-web

ARCHITECTURE.md's edge rule is that browsers never talk to sidecars: every `/api/*` route ends on kvm-web after Caddy. The plan put the routes in kvm-web, and a C++ camera reader would mean V4L2, calibration maths and image encoding in the process that also drives the power pins. A Python sidecar keeps the camera code apart, can crash or be left off without touching kvm-web, and is easy to test with a fake camera, as kvm-bmc is. kvm-web adds only a thin relay, so sessions, roles and the audit log stay where they are, and Caddy needs no change.

The preview is a **polled PNG**, not an MJPEG stream: the standard library has no JPEG encoder, kvm-web's relay answers one request at a time, and thermal cameras are slow anyway (the plan asks for 1 to 5 frames a second). The console fetches a new frame about once a second.

## Routes

All behind the session cookie. Viewers may `GET`; `POST` needs an operator or admin (kvm-web's general rule).

| Method | Path | Answer |
|---|---|---|
| GET | `/api/thermal-camera/status` | `{configured, source, verified, server, fps, width, height, observed_at, stale, frames, error, regions[]}`. `verified` is `false` for a real-camera backend that has not been checked, `null` for the fake. |
| GET | `/api/thermal-camera/reading` | `{observed_at, stale, error, source, server, width, height, min_c, max_c, mean_c, hottest{x,y,fx,fy,c}, scale{min_c,max_c}, regions[{name,x,y,w,h,warn_c,crit_c,min_c,max_c,mean_c,hottest,pixels,state}], alerts[{region,severity,max_c,threshold_c}]}`. `?grid=1` adds `grid{width,height,values[]}`, averaged down to at most 80×60. The monitor token may read this one route. |
| GET | `/api/thermal-camera/frame.png` | The latest frame in false colour (`image/png`, at most 256×192, larger sensors averaged down), on the reading's `scale`. |
| POST | `/api/thermal-camera/snapshot` | Operator or admin. Saves the PNG and the full reading as `<id>.png` and `<id>.json` in `SNAPSHOT_DIR`. `{status, id, saved_at, observed_at, min_c, max_c, hottest, alerts, regions}`. 503 `no_fresh_frame` when the reading is stale, 429 within a second of the last one. Audited as `thermal_camera_snapshot` with the id as target and `{max_c, alerts:[region…]}` as meta (`busy` and `error` results too). |
| GET | `/api/thermal-camera/snapshots` | The newest 50: `{snapshots:[{id, saved_at, max_c, min_c, alerts}]}`. |
| GET | `/api/thermal-camera/snapshots/<id>.png` or `.json` | One saved snapshot. |

When the sidecar is not running, every route answers 503 `thermal_camera_unavailable`; when it runs with `ENABLED=0`, `status` says `configured:false` and the rest answer 503 `thermal_camera_off`.

## Setting it up

1. Copy `config/thermal-camera.conf.example` to `/etc/kvm/thermal-camera.conf` (root, 0600) and set `ENABLED=1`. To try it without a camera, keep `SOURCE=fake`.
2. Run `sudo python3 /opt/pikvm/services/kvm-thermal-camera/main.py --check`. It reads the config, takes one frame and prints the reading, or says what is wrong.
3. Run `install.sh` again, or `sudo systemctl enable --now kvm-thermal-camera`. `install.sh` starts the service only when the file has `ENABLED=1`, and never writes the file itself. `kvm-thermal-camera.service` also needs the file to exist (`ConditionPathExists`).
4. Reload the console: a **Thermal** tab appears.

### Config keys

| Key | Default | Meaning |
|---|---|---|
| `ENABLED` | `0` | `1` turns the camera on (and `/api/capabilities.thermal_camera`). |
| `SOURCE` | `fake` | `fake` or `uvc`. |
| `FPS` | `2` | Frames taken per second, 0.2 to 8. |
| `SERVER` | empty | The server the camera looks at, as named in `bmc-targets.ini`; shown to people and the agent. |
| `STALE_S` | `10` | A reading older than this is stale: no snapshots, and the monitor warns. |
| `SNAPSHOT_DIR`, `SNAPSHOT_KEEP` | `/var/lib/kvm/thermal-camera`, `100` | Where snapshots go, and how many to keep. |
| `SCALE_MIN_C`, `SCALE_MAX_C` | empty | A fixed colour scale; empty follows each frame's range. |
| `REGION_<name>` | none | `x,y,w,h[,warn_c[,crit_c]]`, up to 16 regions (below). |
| `FAKE_WIDTH`, `FAKE_HEIGHT`, `FAKE_AMBIENT_C`, `FAKE_BLOB_C`, `FAKE_HOTSPOT` | `64`, `48`, `27`, `52`, none | The simulated camera. `FAKE_HOTSPOT=x,y,radius,peak_c` adds a fixed hot spot. |
| `UVC_DEVICE`, `UVC_WIDTH`, `UVC_HEIGHT`, `UVC_FFMPEG`, `UVC_UNITS_PER_KELVIN` | `/dev/video0`, `256`, `192`, `/usr/bin/ffmpeg`, `64` | The USB camera (below). |

An unknown key, or a value out of range, stops the service with the line number, rather than being ignored.

### Regions

A region is a rectangle in fractions of the picture, so it survives a change of camera resolution: `REGION_CPU1=0.10,0.20,0.25,0.30,85,95` is a box starting 10 % from the left and 20 % from the top, a quarter of the width wide and 30 % of the height tall. It warns when its hottest pixel reaches 85 °C and is critical at 95 °C. Either threshold may be left empty. Names are lowercased and may use `a-z`, `0-9`, `_` and `-`.

To place them, open the Thermal tab with the server under load, note where each part shows up (the hottest point is marked, and its position is in the reading as `fx`, `fy`), and adjust. The boxes and their temperatures are drawn over the preview.

### Alerts

kvm-monitor raises, for each region over a threshold, `thermal_camera:<region>`: a warning at `warn_c`, a fault at `crit_c`. A camera that has stopped sending frames raises `thermal_camera:stale` (a warning). These go through the usual debouncing, notifications and `/api/alerts` (docs/MONITOR.md). The camera works out each region's state; the monitor only words it.

### The agent

`read_thermal_camera` (read level, no server argument) returns the reading without the grid and without the image. `grid=true` adds the coarse grid and `image=true` the PNG. Like the other read tools it is not written to the audit log; the hosted agent's conversation records the call. A hub without a camera answers `configured:false`.

## The USB camera backend (`SOURCE=uvc`, unverified)

The backend targets the low-cost radiometric USB cameras of the **Topdon TC001 / InfiRay P2** kind (256×192 sensor, about 25 Hz, roughly USD 200 to 250). They are plain UVC devices, need no driver or SDK, plug into a USB port on the hub (through a powered hub: BOM-AND-PORTS.md says every port is in use), and give a real temperature per pixel, which the plan asks for ("overlay max-temp spot reading if radiometric").

What the backend assumes, from the community PyThermalCamera project's notes on the TC001:

- The camera shows up as `/dev/videoN` and offers `256x384` YUYV (`yuyv422`): twice the sensor's height.
- The top half is a picture. The **bottom half** carries one **little-endian 16-bit word per pixel**, in **1/64 kelvin**: `°C = word / 64 − 273.15`.

The service runs `ffmpeg -f v4l2 -input_format yuyv422 -video_size 256x384 -i /dev/video0 -r <FPS> -f rawvideo -pix_fmt yuyv422 -` and parses each frame (`parse_uvc_frame` in `camera_sources.py`). A frame whose temperatures come out below −60 °C or above 700 °C is refused as "not a radiometric frame", which is what a camera in plain picture mode would produce. An `ffmpeg` that stays running but sends nothing for `STALE_S` (at least three frame times) is stopped and started again; a new one is given at least 20 s for its first byte. `UVC_WIDTH`, `UVC_HEIGHT` and `UVC_UNITS_PER_KELVIN` cover a camera with a different sensor size or scale.

The alternative considered was an **MLX90640** (32×24 over I²C, about USD 60). It is cheaper and well documented, but needs the vendor's calibration maths (EEPROM extraction and per-pixel compensation) to give temperatures, has 1/64 of the resolution, and needs I²C wiring to the hub's header. A USB camera fits the plan's "USB thermal camera on the Pi" and keeps the hub's pins free. Another source can be added as a class in `camera_sources.py` with a `read(now)` method returning a `Frame`.

### What is unverified

- **Everything in `SOURCE=uvc`**: the device's modes, the frame layout, the byte order, the 1/64 K scale, and whether ffmpeg passes the frame through untouched. The parser is tested against hand-made buffers in the documented format, not against a camera.
- **Some models may need a vendor command** before they send temperatures (reports say the InfiRay P2 Pro does); the TC001 is reported to send them by default. That command is not implemented.
- **Absolute accuracy**: emissivity, distance and the camera's own calibration are whatever the camera does by default. Bare metal and shiny heat sinks read low. Compare with a reference thermometer before setting thresholds; relative hot spots are what matters for diagnosis (the plan says the same).
- **Load on the hub**: rendering a 256×192 frame in pure Python takes some tens of milliseconds; at 2 frames a second that should be fine on the Orange Pi, but it has not been measured.
- **The sandbox's device rule** (`DeviceAllow=char-video4linux rw`) has not been tried with a real `/dev/video*`.

## Files

- `services/kvm-thermal-camera/main.py`: the sidecar (config, capture loop, HTTP, snapshots).
- `services/kvm-thermal-camera/camera_frames.py`: statistics, regions, false colour and the PNG encoder (zlib only).
- `services/kvm-thermal-camera/camera_sources.py`: the fake and USB sources.
- `src/thermal_camera.cpp`: kvm-web's relay and the capability check.
- `services/kvm-mcp/thermal_camera.py`: the agent tool.
- `services/kvm-monitor/monitor.py` (`evaluate_thermal_camera`): the alerts.
- `web/thermal_camera.js`, the Thermal tab in `web/index.html`.
- `system/kvm-thermal-camera.service`, `config/thermal-camera.conf.example`.
- Tests: `make test-thermal-camera` (`tests/test_thermal_camera.py`), `tests/thermal_camera_ui.test.cjs` (in `make test-frontend`), and the unit's sandbox in `tests/test_system_units.py`.
