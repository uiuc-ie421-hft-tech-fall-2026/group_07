# Supermicro X9 browser console bridge

`kvm-bmc-video` serves the authenticated `/bmc-vnc` WebSocket on loopback. Caddy
checks the hub session before proxying it. Each browser viewer gets a separate
BMC iKVM session, so opening another console does not disconnect existing viewers.

The bridge reads `/etc/kvm/bmc-targets.ini` through systemd's `bmc-config`
credential. It uses the shared target parser, including `password_file`,
`driver = auto`, `web`, and `verify_tls`. With one target, `driver = auto` is
accepted and the ATEN handshake verifies compatibility. With multiple targets,
one explicitly configured `supermicro-x9` target is selected if unique. To
choose another target, set `KVM_BMC_VIDEO_TARGET=x9-lab` in
`/etc/kvm/bmc-video.conf` and restart the service. Other drivers and `web = off`
are rejected. A `password_file` must be readable by the service; with
`DynamicUser=yes`, put it in a systemd credential accessible under
`$CREDENTIALS_DIRECTORY` or use the target's inline password in the protected
INI file. An ordinary root-only file under `/etc/kvm` is not readable directly
by this service.

For `web = auto`, the bridge tries the target's HTTP and HTTPS web interfaces.
An explicit URL uses only that transport. HTTPS certificate validation follows
`verify_tls`. The readiness endpoint obtains an authenticated BMC web session
and checks TCP port 5900; it returns 503 when either step fails. It does not
prove that a target video frame will arrive. Handshake reads and cleanup have
timeouts so a stalled BMC connection cannot retain a viewer indefinitely.
