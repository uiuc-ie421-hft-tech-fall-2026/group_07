#!/bin/bash
# Start the hub inside the lab container: build kvm-web from the mounted checkout, then run
# kvm-web, kvm-hub and Caddy the way the systemd units do, with lab-only state under /lab.
# No hardware is driven: the front-panel pins are a fake `pinctrl`, netboot stays off, and the
# managed BMCs are the fake_bmc.py containers in compose.yaml. The network is real, though:
# discover_bmcs can ping and fingerprint any network the container reaches (see README.md).
set -euo pipefail

SRC=/src
LAB=/lab
PASSWORD="${LAB_PASSWORD:-lab-password-123}"
BMC_USER="${BMC_USER:-lab}"
BMC_PASSWORD="${BMC_PASSWORD:-lab-bmc-password}"

mkdir -p "$LAB"/{build,bin,etc,state/agent,state/sessions,state/audit,state/diagnostics,state/inventory} \
    "$LAB"/{run/config,run/uploads,run/netboot/images}

echo "lab: building kvm-web..."
# From scratch every time, as install.sh does: `restart hub` keeps /lab/build, and the
# Makefile does not list every header an object depends on.
make -s -B -C "$SRC" -j"$(nproc)" BUILD_DIR="$LAB/build" all

# Sign-in: the same Argon2id format scripts/gen_password.sh writes.
hash_password() {
    printf '%s' "$PASSWORD" | argon2 "$(openssl rand -base64 16)" -id -e -t 3 -m 16 -p 4
}
printf 'admin:%s:admin\noperator:%s:operator\n' "$(hash_password)" "$(hash_password)" > "$LAB/etc/auth.conf"
chmod 600 "$LAB/etc/auth.conf"

# Front-panel pins: a pretend target. A press on the power pin toggles it, and the power LED
# pin reads back the result, so the console's power state and controls have something to show.
cat > "$LAB/run/config/gpio_pinout.conf" <<'EOF'
POWER_PIN=17
POWER_PRESS_MS=200
RESET_PIN=27
RESET_PULSE_MS=200
CMOS_CLEAR_PIN=22
CMOS_PULSE_MS=500
POWER_LED_PIN=23
POWER_LED_ACTIVE_HIGH=1
EOF
echo on > "$LAB/state/target-power"
cat > "$LAB/bin/pinctrl" <<'EOF'
#!/bin/sh
# Fake Raspberry Pi pinctrl for the lab. Logs every call to /lab/state/pinctrl.log.
state=/lab/state/target-power
printf '%s %s\n' "$(date +%T)" "$*" >> /lab/state/pinctrl.log
case "$1 $2 $3" in
    "set 17 dl")  # power button pressed
        if [ "$(cat "$state")" = on ]; then echo off > "$state"; else echo on > "$state"; fi ;;
    "get 23 "*)
        if [ "$(cat "$state")" = on ]; then echo "23: ip | hi"; else echo "23: ip | lo"; fi ;;
esac
exit 0
EOF
chmod 755 "$LAB/bin/pinctrl"

# BMC targets: the fake BMC containers, at LAB_BMC_ACCESS (read unless set to control).
{
    printf '[hub]\naudit_log = %s/state/bmc-mcp.jsonl\npoll_seconds = %s\n' "$LAB" "${LAB_POLL_SECONDS:-20}"
    while read -r name host description; do
        [ -n "$name" ] || continue
        printf '\n[%s]\ndescription = %s\nhost = %s\nuser = %s\npassword = %s\naccess = %s\n' \
            "$name" "$description" "$host" "$BMC_USER" "$BMC_PASSWORD" "${LAB_BMC_ACCESS:-read}"
        printf 'driver = auto\nweb = off\nredfish = http://%s:8000\n' "$host"
    done <<'EOF'
rack-a1 bmc-a1 Fake server, healthy
rack-a2 bmc-a2 Fake server, overheating slot and a PCI error
rack-b1 bmc-b1 Fake server, powered off
rack-b2 bmc-b2 Fake server whose BMC does not answer
EOF
} > "$LAB/etc/bmc-targets.ini"
chmod 600 "$LAB/etc/bmc-targets.ini"

# Caddy: the routes of config/Caddyfile, served as plain HTTP on :8080 from the mounted web folder.
python3 - "$SRC/config/Caddyfile" "$LAB/etc/Caddyfile" <<'EOF'
import sys
text = open(sys.argv[1]).read()
def swap(old, new):
    global text
    if old not in text:
        sys.exit(f"lab: config/Caddyfile no longer contains {old!r}; update lab/hub-start.sh")
    text = text.replace(old, new, 1)
swap("kvm.lab {", "http://:8080 {")
swap("\ttls internal\n\n", "")
# install.sh links web/hid_mappings.csv to config/; the mount is read-only, so serve it from there.
swap("\t\t\thandle {\n\t\t\t\troot * /opt/pikvm/web\n",
     "\t\t\thandle /hid_mappings.csv {\n\t\t\t\troot * /src/config\n\t\t\t\tfile_server\n\t\t\t}\n\n"
     "\t\t\thandle {\n\t\t\t\troot * /src/web\n")
open(sys.argv[2], "w").write(text)
EOF
caddy validate --config "$LAB/etc/Caddyfile" --adapter caddyfile >/dev/null 2>"$LAB/state/caddy-validate.log" \
    || { cat "$LAB/state/caddy-validate.log"; exit 1; }

# kvm-web serves web/ and reads config/ relative to its working directory. Its unit also loads
# /etc/pikvm/netboot.conf, installed from config/netboot.conf: pass those values on (the boot
# server's address among them), with the files kvm-web writes or reads under /lab. ENABLE
# stays 0, and nothing here starts DHCP or TFTP.
mapfile -t netboot_env < <(grep -E '^[A-Z_]+=' "$SRC/config/netboot.conf")
ln -sfn "$SRC/web" "$LAB/run/web"
cd "$LAB/run"
env PATH="$LAB/bin:$PATH" "${netboot_env[@]}" PORT=8000 LOG_LEVEL=info LISTEN_ADDR=127.0.0.1 \
    KVM_HUB_TOKENS="$LAB/etc/hub-tokens" KVM_AUTH_CONF="$LAB/etc/auth.conf" KVM_SESSION_DIR="$LAB/state/sessions" \
    KVM_AUDIT_PATH="$LAB/state/audit/actions.jsonl" KVM_AUTH_DISABLED=0 KVM_COOKIE_SECURE=0 \
    KVM_BMC_VERIFIED=0 NETBOOT_IMAGE_ROOT="$LAB/run/netboot/images" \
    NETBOOT_MENU_PATH="$LAB/run/netboot/http/boot/menu.ipxe" \
    NETBOOT_RESCUE_ROOT="$LAB/run/netboot/rescue" \
    KVM_MEMORY_FINDINGS_PATH="$LAB/state/diagnostics/memory.jsonl" \
    KVM_INVENTORY_PATH="$LAB/state/inventory/snapshots.jsonl" \
    "$LAB/build/kvm-web" &
web_pid=$!

cd "$SRC"
env KVM_WEB_URL=http://127.0.0.1:8000 KVM_BMC_TARGETS="$LAB/etc/bmc-targets.ini" \
    KVM_HUB_TOKENS="$LAB/etc/hub-tokens" KVM_AGENT_CONF="$LAB/etc/agent.conf" \
    KVM_AGENT_STATE="$LAB/state/agent" KVM_HOST=localhost \
    /opt/hub-venv/bin/python3 services/kvm-hub/hub.py serve --listen 127.0.0.1:8003 &
hub_pid=$!

caddy run --config "$LAB/etc/Caddyfile" --adapter caddyfile 2>"$LAB/state/caddy.log" &
caddy_pid=$!

# `docker compose stop` sends TERM: pass it on to the three, and let them finish before exiting.
stop_hub() { kill "$web_pid" "$hub_pid" "$caddy_pid" 2>/dev/null || true; wait; }
trap 'stop_hub; exit 143' TERM
trap 'stop_hub; exit 130' INT

echo "lab: hub is starting. Open http://localhost:${LAB_PORT:-8080} and sign in as admin / $PASSWORD"
# If any of the three exits, stop the container so the failure is visible in `docker compose ps`.
ended= status=0
wait -n -p ended "$web_pid" "$hub_pid" "$caddy_pid" || status=$?
case "$ended" in
    "$web_pid") name=kvm-web ;;
    "$hub_pid") name=kvm-hub ;;
    "$caddy_pid") name=Caddy ;;
    *) name="a hub process" ;;
esac
echo "lab: $name exited with status $status; stopping." >&2
# kvm-web and kvm-hub log to the container; Caddy logs to a file.
if [ "$ended" = "$caddy_pid" ]; then tail -n 20 "$LAB/state/caddy.log" >&2 || true; fi
stop_hub
exit 1
