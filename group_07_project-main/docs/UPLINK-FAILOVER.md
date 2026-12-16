# Uplink failover (S5): WireGuard over the LAN, or over 5G

The hub reaches the outside world through a WireGuard tunnel to a VPS
(`plans/04-connectivity-security-interface/02-5g-wireguard.md`). `kvm-uplink`
(`scripts/uplink_failover.py`) keeps that tunnel up when the site LAN fails by moving **one host
route**, the endpoint's `/32`, between the LAN and the 5G modem. WireGuard sends to its endpoint by
the routing table, so the next keepalive leaves by the other uplink, and the VPS follows the new
source address by itself. Nothing restarts: not `wg-quick`, not the modem, not the hub.

## The rule

Every `INTERVAL_S` seconds it pings `PROBE` (the endpoint, by default) once out of each uplink,
`ping -I <iface>`, whichever carries the route now.

- **On the LAN:** `FAIL_AFTER` misses in a row from the LAN move the route to the modem, if the
  modem answers. When neither answers, nothing moves.
- **On the modem:** `RECOVER_AFTER` answers in a row from the LAN move it back.
- **At start, or after someone changes the route by hand:** it takes the LAN if it answers, else
  the modem.

The route goes `via` the uplink's default gateway, or on the device alone for a point-to-point
modem. With the defaults (5 s, 3 misses) a cut LAN moves the tunnel in about 15–20 s, then one
WireGuard keepalive (`PersistentKeepalive=25` on the hub's peer) re-establishes it. That is
inside the plan's 60 s.

## Set up

1. Bring up the modem (ModemManager, `wwan0`) with a **higher route metric** than the LAN, so
   that everything else keeps preferring the LAN.
2. Bring up WireGuard with `wg-quick@wg0` (keys in `/etc/wireguard/`, never in git). Give the
   hub's peer `PersistentKeepalive = 25`.
3. `cp /opt/pikvm/config/uplink.conf.example /etc/kvm/uplink.conf`. Set `ENABLE=1` and `TARGET`
   (the endpoint's IPv4 address), and check the interface names.
4. `systemctl enable --now kvm-uplink`, then check:
   - `python3 /opt/pikvm/scripts/uplink_failover.py status`
   - `GET /hub/api/uplink` (any signed-in console user)
5. Unplug the site LAN. `journalctl -u kvm-uplink` logs the switch, and the console stays
   usable over 5G. Replug it, and the tunnel returns to the LAN without anyone restarting
   WireGuard.

The service runs as root with only `CAP_NET_ADMIN` and `CAP_NET_RAW`. `/etc/kvm/uplink.conf`
accepts only the settings in the example, and an unknown key is an error, not ignored.

## Status

`/run/kvm-uplink/status.json` holds the last round, and `GET /hub/api/uplink` serves it in the
API catalogue's shape:

```json
{"configured": true, "active": "eth", "iface": "end0", "rtt_ms": 12.3, "reachable": true,
 "wg": true, "handshake_age_s": 40, "since": "...", "switches": [{"to": "primary", "reason": "..."}]}
```

`wg` is true when the tunnel's latest handshake is under 3 minutes old. Before the service has
run, the route answers `configured: false`, with a hint.

## Tested, and not

- `tests/test_uplink_failover.py` (`make test-uplink`) checks the rule with fake commands.
- As root, the same tests build two uplinks from network namespaces (veth pairs to two
  "routers" that both answer as the endpoint). They cut the LAN, see the route and the pings
  move to the modem, restore it, and see them move back.
- Not tested: a real 5G modem, a real WireGuard handshake moving to a new source address
  through carrier NAT, and the time to recover end to end. Those are the hardware half
  (`plans/USER-TODO.md`).
