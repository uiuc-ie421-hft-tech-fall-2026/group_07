# Virtual lab

Run the hub on a laptop with no hardware: the real `kvm-web`, `kvm-hub` and Caddy routes, with four
fake BMC servers and a pretend front panel beside them. It is for working on the console, the Hub and
Servers pages, the BMC tools and the hub agent when you are away from the Pi. It does not replace a
test on the boards.

## Start it

You need Docker (Docker Desktop on macOS or Windows). From `group_07_project-main/`:

```sh
docker compose -f lab/compose.yaml up --build
```

Open <http://localhost:8080> and sign in as `admin` with the password `lab-password-123`
(`operator` has the same password). The first start downloads packages and takes a few minutes;
later starts are much quicker.

Check that everything is wired up:

```sh
docker compose -f lab/compose.yaml exec hub python3 /src/lab/check.py
```

Stop it and delete its state:

```sh
docker compose -f lab/compose.yaml down
```

## What you get

| Piece | In the lab |
| --- | --- |
| `kvm-web` | Built from your checkout when the hub container starts, running like `system/kvm-web.service`, with lab paths and plain-HTTP cookies |
| `kvm-hub` and the BMC tools (`services/kvm-mcp`) | Running unmodified, pointed at the fake BMCs |
| Caddy | The routes of `config/Caddyfile`, as plain HTTP on port 8080 |
| Servers page | Four servers: `rack-a1` healthy, `rack-a2` with a critical slot temperature and a PCI error, `rack-b1` powered off, `rack-b2` unreachable |
| Front-panel pins | A fake `pinctrl`. The console's power on/off works against a pretend target and the power LED follows it; reset and CMOS clear are logged to `/lab/state/pinctrl.log` in the hub container |

The fakes are the only servers the hub manages, but the container can reach your network. The BMC
tools' `discover_bmcs` sends an IPMI ping (UDP 623) to every address of a network you name, your
LAN included, and with `fingerprint` reads each answering BMC's web page; without a network it
sweeps the hub's /24 on the lab's own Docker network. The hub agent can call it too.

Your checkout is mounted read-only, so:

- a change under `web/` shows up on the next browser refresh;
- a change under `services/` or `src/` needs `docker compose -f lab/compose.yaml restart hub`.

## What is not here

- **Video and keyboard/mouse.** The console shows "No signal" and the alert "Keyboard and mouse
  output unavailable". There is no capture node, MediaMTX or Pico in the lab.
- **Netboot.** It stays off; the lab never starts DHCP or TFTP.
- **HTTPS.** The lab is plain HTTP on loopback, so the Hub page's certificate steps and `/ca.crt`
  report that there is no certificate authority.
- **Real BMC behaviour.** `fake_bmc.py` serves a tidy standard Redfish tree. It has no IPMI, no
  vendor quirks, no fan control and no console screenshot, so the Supermicro, Dell and IPMI drivers
  are not exercised. Passing here says nothing about a real X9 or iDRAC.
- **The BMC console, sidecar and monitor.** `kvm-bmc-video` (the browser console for an X9's
  iKVM), the BMC sidecar `kvm-bmc` (sensor cache and fan control) and `kvm-monitor` are not
  started. With no sidecar, `/api/bmc/*` answers `bmc_unavailable`; with `KVM_BMC_VERIFIED` left
  at 0, the console shows no BMC readings or fan panel; and with no monitor, nobody is told about
  the fake servers' problems.
- **The hub agent** is off until you set it up on the Hub page with your own model key or endpoint.

## Disposable disk-client WSS check

Use an x86-64 Linux machine with Caddy, iproute2, and Python with the
`websockets.asyncio` API. From `group_07_project-main/`, start the check in its
own network namespace.

```sh
unshare --user --map-root-user --net sh -c 'ip link set lo up && python3 tests/usb_client_wss_lab.py'
```

The check uses the committed Linux download, the project's Caddy
`/ws/client` handler, a fresh local CA, and stand-in hub and WebSocket endpoints.
It sends NBD reads for two temporary files, including a callback over IPv6
loopback, and compares their hashes before and after serving them. It verifies
that an unoffered or stale path is refused, that a revoked token cannot
reconnect, and that unmount and client exit close the NBD connection. It also
reports whether the existing NBD connection survives the stand-in hub's explicit
control socket disconnect.

On Windows, with the same Python dependency and `caddy.exe` on PATH, run
`python tests/usb_client_wss_lab.py --windows-admission` to verify WSS admission,
the mock listing and revoked reconnects using the committed Windows download.
This mode sends no serve command and opens no NBD listener. A plain image file
cannot satisfy the Windows client's volume lock, so the Windows data-path run
still requires a designated disposable volume in an isolated environment.
See [R07](../../plans/REMOTE-ACCEPTANCE-2026-12-19.md#r07) for physical acceptance.

## Settings

Set these in the environment before `docker compose up`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `LAB_PORT` | `8080` | Port on your machine (loopback only) |
| `LAB_PASSWORD` | `lab-password-123` | Console password for `admin` and `operator` |
| `LAB_BMC_ACCESS` | `read` | `control` lets the BMC tools change power and boot settings on the fakes |
| `LAB_POLL_SECONDS` | `20` | How often the hub polls the fake BMCs |

To try an agent on another machine's path, issue a token and call `/mcp`:

```sh
docker compose -f lab/compose.yaml exec hub env KVM_HUB_TOKENS=/lab/etc/hub-tokens \
    python3 /src/services/kvm-hub/hub.py token add laptop --access read
```

The command prints setup steps written for a real hub (`https://kvm.lab`, a certificate to trust),
and so do the Hub page's connect steps (`https://localhost/mcp` and a `.local` name). In the lab,
skip those and use `http://localhost:8080/mcp` (or your `LAB_PORT`) with the token as a bearer
token.

To add or change a fake server, edit the list in `hub-start.sh` and the matching service in
`compose.yaml`. `fake_bmc.py --help` lists the scenarios.

## Files

| File | Purpose |
| --- | --- |
| `compose.yaml` | The hub and the four fake BMC containers |
| `Dockerfile` | One image for all of them: the hub's packages, no source |
| `hub-start.sh` | Builds `kvm-web`, writes the lab's config and starts the three hub processes |
| `fake_bmc.py` | The fake Redfish BMC (standard library only) |
| `check.py` | Signs in and confirms each fake server shows the expected state |
| [Recovery walkthrough](RECOVERY-WALKTHROUGH.md) | Browser steps, repeatable fixture and UI06 results |
