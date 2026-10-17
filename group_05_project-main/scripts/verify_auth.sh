#!/bin/bash
# Smoke-test Feature 4 auth/audit against a running kvm-web.
# Usage: bash scripts/verify_auth.sh [base_url] [username]; prompts for the password
set -euo pipefail
BASE="${1:-https://kvm.lab}"
USER_NAME="${2:-admin}"
umask 077
CK="$(mktemp)"
BODY="$(mktemp)"
trap 'rm -f "$CK" "$BODY"' EXIT

echo "== unauthenticated /api/power =="
code=$(curl -s -o /dev/null -w "%{http_code}" "$BASE/api/power")
echo "HTTP $code (expect 401)"
[[ "$code" == "401" ]] || { echo FAIL; exit 1; }

echo "== login =="
# Read from the terminal and encode JSON without putting the password in argv.
python3 - "$USER_NAME" > "$BODY" <<'PY'
import getpass, json, sys
json.dump({"username": sys.argv[1], "password": getpass.getpass("Password: ")}, sys.stdout)
PY
curl -fsS -c "$CK" -H 'Content-Type: application/json' \
  --data-binary "@$BODY" \
  "$BASE/api/auth/login" >/dev/null
echo

echo "== authenticated /api/files (read only) =="
curl -fsS -b "$CK" "$BASE/api/files"
echo

echo "== /api/auth/me =="
curl -s -b "$CK" "$BASE/api/auth/me"
echo

echo "== /api/capabilities =="
curl -s -b "$CK" "$BASE/api/capabilities"
echo

echo "== /api/audit?limit=3 =="
curl -s -b "$CK" "$BASE/api/audit?limit=3"
echo

echo "== /control upgrade without cookie =="
code=$(curl -s -o /dev/null -w "%{http_code}" \
  -H 'Connection: Upgrade' -H 'Upgrade: websocket' \
  -H 'Sec-WebSocket-Version: 13' -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' \
  "$BASE/control")
echo "HTTP $code (expect 401)"
[[ "$code" == "401" ]] || { echo FAIL; exit 1; }

echo "OK"
