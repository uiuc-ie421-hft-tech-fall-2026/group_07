# Supermicro ATEN browser console bridge

`kvm-bmc-video` serves the authenticated `/bmc-vnc` WebSocket on loopback. Caddy
checks the hub session before proxying it. One bridge serves every ATEN target in
`bmc-targets.ini` at once; each connection names one with `/bmc-vnc?server=<name>`.

## Which servers, and which one a connection gets

A target is served when its driver is `supermicro-x9`, `supermicro` or `auto` (the
ATEN handshake then checks it) and its `web` is not `off`. `GET /bmc-video-servers`
lists them, sorted, with each one's `access`, whether it is view only, whether
the console page may offer **Wake** on a sleeping display (see below), and the
default:

```json
{"servers": [{"name": "x10", "access": "control", "view_only": false, "wake": true},
             {"name": "x9-lab", "access": "read", "view_only": true, "wake": false}],
 "default": "x9-lab"}
```

A connection or readiness check without `?server=` gets the default:
`KVM_BMC_VIDEO_TARGET` from `/etc/kvm/bmc-video.conf` when set (it must name a
served target: a configuration in which it does not is refused rather than
silently falling back), else the only `supermicro-x9` target, else the only
served target. With no default the bridge answers 400 and lists the names to
pick from. A name that is not served (unknown, blank, repeated, or not a
`bmc-targets.ini` name) is refused with 404 `Unknown BMC server`; the bridge
never repeats or logs the name a browser sent. With no served target at all the
list is empty and these requests are refused with 404.

## View only and control

`access` in `bmc-targets.ini` decides what the console may do on that server. With
`access = read` (the default) the bridge drops the browser's key, pointer and
clipboard messages before they reach the BMC; the screen and the messages viewing
needs (SetPixelFormat, SetEncodings, FramebufferUpdateRequest, and ATEN's video
start `37 07 07 80`, which the page sends once before its first update request)
still pass. Without that video start a BMC may keep the session open and never
draw. With
`access = control` or `full` everything passes. The console page also turns its
input off for a view-only server, but the bridge enforces it whatever the page
does.

### Waking a view-only server's display

When a host's display sleeps, an X9 sends only "screen off" and the console page
offers **Wake**, which sends one Left Shift press and release. On a view-only
server this is off by default, because waking can raise the server's power draw
or change its fan curve by changing its power state. An admin turns it on in
Settings (the gear): **Let view-only consoles wake a sleeping display**. The hub
keeps the setting (`services/kvm-hub/console_settings.py`), and the bridge asks
kvm-hub for it on loopback (`GET /hub/bmc-video-settings` at `KVM_HUB_URL`,
default `http://127.0.0.1:8003`) each time a view-only viewer asks to wake and
each time the page lists the servers, so a change takes effect at once, with no
restart; when the hub does not answer it counts as off. With it on, the bridge
takes a view-only viewer's ATEN key event that is exactly a Left Shift press
(`04 00 01 00 00 00 00 00 e1` and 9 zero bytes, noVNC's `atenKeyEvent` for HID
usage 0xE1) as a request, drops it, and sends its own press and release in one
write, so the browser shapes no bytes and Shift is never left held. It does so at
most once every 5 s per server, across its viewers, so reconnecting gains
nothing (`WAKE_INTERVAL_S`; a press sooner is dropped without asking the hub),
and logs `View-only wake sent: <server>`. Every other key, the browser's own
release, a Shift sent with another key, the mouse and the clipboard are still
dropped. With it off the page shows the asleep state and
"Waking is off for view-only consoles; an admin can turn it on in Settings", and
the bridge drops the press as before.

## One viewer per server

An ATEN BMC serves one iKVM session, so each server keeps one active viewer.
Opening the console in a new tab takes that server over (`takeover=1`, which the
page sends on its first attempt); the displaced tab is closed with 4009 and offers
a reload to take over again. Automatic reconnects do not take over: they are closed
with 4010 `Viewer already open`. Viewers of different servers never wait for or
displace each other, and each server has its own readiness check, since an X9
allows few web sessions.

When a viewer ends (the tab closes or drops, a takeover, an ended session, a
narrowed access), the bridge releases the keys and mouse buttons it forwarded that
are still down, the buttons at the last pointer position, before it closes the
iKVM connection; a BMC that does not take them delays the close by at most 1 s. A
stopped or restarted service releases nothing. Not yet checked on hardware.

A viewer that fails before video starts is closed with the step it stopped at, so
the page can say why: 4011 the BMC's web login failed, 4012 its iKVM port did not
answer, 4013 the iKVM handshake failed. The journal line names the step too
(`iKVM connection ended: x9-lab login TimeoutError`).

`/bmc-vnc` accepts a browser whose Origin is the Host Caddy passes on, or one
of the names in `EXTRA_HOSTS` (from `/etc/kvm/hub-network.conf`) or
`KVM_BMC_VIDEO_ORIGINS` (in `/etc/kvm/bmc-video.conf`), space separated. A
Cloudflare Tunnel rewrites Host to `kvm.lab`, so list its public name there.

## Configuration

The bridge reads `/etc/kvm/bmc-targets.ini` directly. It uses the shared target
parser, including `password_file`, `driver`, `web`, `access` and `verify_tls`.
`install.sh` always enables the service; with no served target it idles with an
empty list.

The service runs with `DynamicUser=yes` because it parses hostile BMC traffic.
It has no general access to `/etc/kvm`; its only grant is the supplementary
group `kvmconf`. `install.sh` and `scripts/activate_release.sh` create that
group and normalize this layout on every run:

- `/etc/kvm` is `0710 root:kvmconf`. The bridge can traverse the fixed paths it
  needs but cannot list the directory, so the other credentials there (which
  keep their own `0600` modes) are not exposed to it.
- `/etc/kvm/bmc-targets.ini` is `0640 root:kvmconf`.
- `/etc/kvm/secrets` is `2750 root:kvmconf`. Its setgid bit makes files and
  folders an operator creates there inherit group `kvmconf`; files in it are
  normalized to `0640` and folders to `2750`.

That group grant applies to every file in the folder, so keep only BMC password
files there. A `password_file` is relative to `/etc/kvm`, as it is for kvm-hub;
keep password files in that secrets folder, where `password_file = secrets/x9-lab`
works for both. After symlinks resolve the path must stay inside the folder, so
the INI cannot redirect this network-facing service to an arbitrary file. The
setgid folder means no `chown` is needed for a new password file. With a
restrictive umask, make it group-readable too (`chmod 0640` on the file); the
next install or release activation also repairs it. An editor that replaces
`/etc/kvm/bmc-targets.ini` rather than writing it in place can likewise drop
its group; then restore `root:kvmconf` and mode `0640` or let the next install
or activation do so. An inline password in the protected INI file also works.

The bridge checks the INI and each password file it uses at a request or new
connection, never per video frame. An edit therefore applies without a restart.
A malformed or unreadable edit keeps the last good configuration; the journal
names only the error type because parser errors can quote a secret line, but a
permission error also names the file it could not read. An in-flight viewer
keeps the target definition it opened with and still owns that server's one
ATEN session for unrelated edits and credential rotation. An explicit change
from control/full to read closes that viewer so its old write-capable input
relay cannot outlive the new permission; it may reconnect as view-only.
Other edits apply to new connections. Restarting with
`sudo systemctl restart kvm-bmc-video` remains a fallback after correcting
permissions: with the layout above the service starts even without an INI and
loads the correct configuration as it appears.

The web login sends the target's BMC password. For `web = auto`, the bridge
uses HTTPS only; it does not fall back to HTTP. An explicit URL uses only that transport:
`web = https://<bmc>` keeps the login on TLS, and `web = http://<bmc>` is the
exception for a BMC on an isolated management network. HTTPS uses kvm-mcp's TLS
settings: with `verify_tls` on, certificates and host names are checked; with it
off, they are not, and TLS 1.0 and old ciphers are allowed, since X9 firmware
speaks only TLS 1.0. Handshake reads and cleanup have timeouts so a stalled BMC
connection cannot retain a viewer indefinitely.
For an old self-signed HTTPS BMC, set `web_cert_sha256` to the reviewed SHA-256
fingerprint of its leaf certificate. The bridge compares the certificate before
sending credentials and refuses a changed certificate, including redirects to
another origin. This pins the bridge login only; `verify_tls` controls other
BMC clients. Review and update the pin after an intentional certificate rotation.

The bridge logs its web sessions out (`/cgi/logout.cgi`): a readiness check's as
soon as it has the token, a failed login's at once, and a viewer's after its iKVM
connection closes. A logout runs on its own thread; one that fails, or a BMC without
the page, changes nothing for the viewer. A stopped or restarted service does not log
out its open viewers. Not yet checked on hardware: that a readiness check's logout
leaves another open viewer of the same BMC user running, and that the BMC frees the
session slot.

The readiness endpoint `/bmc-video-ready?server=<name>` (the default without a
name) obtains an authenticated BMC web session for that server and checks its TCP
port 5900; it returns 503 when either step fails. It does not prove that a target
video frame will arrive. Each server has its own check: one runs at a time per
server, and its answer is kept for 30 s after a success and 10 s after a failure,
so page loads do not each log in to the BMC. A request is answered within 9 s,
under the 10 s websockets allows for the opening handshake: if the check is still
running, the answer is 503 `Still checking the BMC iKVM` and the check finishes
in the background for later requests. Once a kept failure expires, a request
waits up to 3 s for the new check before repeating the failure.

## The console page

The console view (`web/app.js`) shows one server at a time. The rack page opens it
as `/#console=<name>` for the server marked as the IP-KVM console's machine;
a plain `/#console` is the IP-KVM console's own machine and uses the bridge's
default. With two or more servers the bottom bar has a **Server** picker, which
changes the fragment. The page lists the servers, checks the chosen one's
readiness, and loads `bmc-console.html?server=<name>` (with `view_only=1` for a
view-only server) over capture video; a change of server closes the old viewer
and opens the new one, and a late answer for the previous choice is ignored. A
`Still checking` answer is asked again every 3 s, at most five times. Shared
frames for `console_screenshot` name the server they show
(`/hub/api/console/frame?server=<name>`); a frame is dropped if the server or
the page changed while it was encoded.

Capture video and the hub's own keyboard and mouse reach the machine the IP-KVM
is cabled to. For a named server they are used only when the rack layout marks
that server as the console's machine; otherwise they stay off and say why, so a
picture or a keystroke never goes to a machine other than the one shown. While
nothing is on screen the stage says so in plain words: the server, the sources
tried, how far the BMC video got ("Connecting to x9-lab's BMC video…",
"Connected, but no picture yet", or "Couldn't connect at <time>: <why>"), why
the hub's capture is not used ("The hub's HDMI capture and keyboard are cabled to
x10, not x9-lab"), and a **Retry** button. `bmc-console.html` reports each step
("connecting", "connected") and the reason a viewer failed. It gives up on a BMC
that does not finish the handshake in 45 s or draw in 20 s; the console gives up
on a page that reports nothing for 60 s.
