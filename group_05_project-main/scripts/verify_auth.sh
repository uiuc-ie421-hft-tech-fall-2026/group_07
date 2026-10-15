#!/bin/bash
# Smoke-test Feature 4 auth/audit against a running kvm-web.
# Usage: ./scripts/verify_auth.sh [base_url]
set -euo pipefail
BASE="${1:-http://127.0.0.1:8000}"
CK="$(mktemp)"
trap 'rm -f "$CK"' EXIT

echo "== unauthenticated /api/power =="
code=$(curl -s -o /dev/null -w "%{http_code}" "$BASE/api/power")
echo "HTTP $code (expect 401)"
[[ "$code" == "401" ]] || { echo FAIL; exit 1; }

echo "== login =="
curl -s -c "$CK" -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"changeme"}' \
  "$BASE/api/auth/login" | tee /tmp/kvm-login.json
echo

echo "== authenticated /api/power =="
curl -s -b "$CK" "$BASE/api/power"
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
