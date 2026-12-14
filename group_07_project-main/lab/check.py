#!/usr/bin/env python3
"""Check a running lab: sign in through Caddy, ask the hub to poll every fake BMC, and compare
each server's state with its scenario. Run it inside the hub container:

    docker compose -f lab/compose.yaml exec hub python3 /src/lab/check.py

Exits 0 when everything matches, 1 otherwise.
"""

import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("LAB_URL", "http://127.0.0.1:8080")
PASSWORD = os.environ.get("LAB_PASSWORD", "lab-password-123")
EXPECTED = {"rack-a1": "ok", "rack-a2": "attention", "rack-b1": "off", "rack-b2": "unreachable"}

opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
                                     urllib.request.ProxyHandler({}))


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
    try:
        with opener.open(request, timeout=60) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def main():
    failures = []

    def expect(label, ok, detail=""):
        print(f"{'ok  ' if ok else 'FAIL'} {label}{' - ' + detail if detail else ''}")
        if not ok:
            failures.append(label)

    status, _ = call("GET", "/api/capabilities")
    expect("signed-out API request is refused", status == 401, f"HTTP {status}")
    status, body = call("POST", "/api/auth/login", {"username": "admin", "password": PASSWORD})
    expect("admin can sign in", status == 200, f"HTTP {status}")
    if status != 200:
        return 1
    status, body = call("GET", "/api/agent/observation")
    power = (json.loads(body).get("power") or {}).get("state") if status == 200 else None
    expect("console reads the pretend target's power LED", power in ("on", "off"), f"power {power}")

    call("POST", "/hub/api/fleet/refresh", {})
    servers = {}
    for _ in range(30):  # the unreachable server takes a few seconds of timeouts to settle
        status, body = call("GET", "/hub/api/fleet")
        servers = {server["name"]: server for server in json.loads(body).get("servers", [])} if status == 200 else {}
        if servers and all(server.get("state") not in (None, "unknown") for server in servers.values()):
            break
        time.sleep(2)
    for name, wanted in EXPECTED.items():
        got = (servers.get(name) or {}).get("state")
        attention = (servers.get(name) or {}).get("attention") or []
        expect(f"{name} is {wanted}", got == wanted, f"got {got}" + (f"; {'; '.join(attention)}" if attention else ""))
    print("\nAll checks passed." if not failures else f"\n{len(failures)} check(s) failed.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
