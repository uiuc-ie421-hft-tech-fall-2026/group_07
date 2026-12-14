# Supermicro X9 browser console bridge

`kvm-bmc-video` serves the authenticated `/bmc-vnc` WebSocket on loopback. Caddy
checks the hub session before proxying it. The X9 bridge keeps one active iKVM
viewer. Opening the console in a new tab takes over; automatic reconnects cannot
displace it. A displaced tab offers a reload to take over again.

`/bmc-vnc` accepts a browser whose Origin is the Host Caddy passes on, or one
of the names in `EXTRA_HOSTS` (from `/etc/kvm/hub-network.conf`) or
`KVM_BMC_VIDEO_ORIGINS` (in `/etc/kvm/bmc-video.conf`), space separated. A
Cloudflare Tunnel rewrites Host to `kvm.lab`, so list its public name there.

The bridge reads `/etc/kvm/bmc-targets.ini` through systemd's `bmc-config`
credential. It uses the shared target parser, including `password_file`,
`driver = auto`, `web`, and `verify_tls`. With one target, `driver = auto` is
accepted and the ATEN handshake verifies compatibility. With multiple targets,
one explicitly configured `supermicro-x9` target is selected if unique. To
choose another target, set `KVM_BMC_VIDEO_TARGET=x9-lab` in
`/etc/kvm/bmc-video.conf` and restart the service. Other drivers and `web = off`
are rejected.

The service runs with `DynamicUser=yes` and cannot open `/etc/kvm`, so the unit
also loads `/etc/kvm/secrets` (root, 0700) as the systemd credential
`bmc-secrets`: each file there arrives as
`bmc-secrets_<its path inside, with / as _>`. A `password_file` is relative to
`/etc/kvm`, as it is for kvm-hub, so keep password files in that folder;
`password_file = secrets/x9-lab` works for both. A `password_file` that names a
credential the unit loads, such as `secret` from a drop-in's
`LoadCredential=secret:...`, is read from that credential. Any other
`password_file` stops the service with an error naming `/etc/kvm/secrets`; an
inline password in the protected INI file also works. The service reads these
copies when it starts, so after changing the INI file or a password file run
`sudo systemctl restart kvm-bmc-video`. `install.sh` and
`scripts/activate_release.sh` create the folder; the unit does not start
without it. The unit loads every file in the folder, so keep only BMC password
files there: anything else in it becomes readable by this browser-facing
service.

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

The readiness endpoint `/bmc-video-ready` obtains an authenticated BMC web
session and checks TCP port 5900; it returns 503 when either step fails. It does
not prove that a target video frame will arrive. One check runs at a time, and
its answer is kept for 30 s after a success and 10 s after a failure, so page
loads do not each log in to the BMC. A request is answered within 9 s, under
the 10 s websockets allows for the opening handshake: if the check is still
running, the answer is 503 `Still checking the BMC iKVM` and the check finishes
in the background for later requests. The console page keeps its first answer,
so once a kept failure expires, a request waits up to 3 s for the new check
before repeating the failure.
