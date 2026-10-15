#!/bin/bash
# Generate an auth.conf line for kvm-web.
# Usage: ./scripts/gen_password.sh [username] [password] [role]
#        ./scripts/gen_password.sh 'my-secret'          # admin / admin
set -euo pipefail

USER_NAME="admin"
ROLE="admin"
PASSWORD=""

if [[ $# -eq 1 ]]; then
  PASSWORD="$1"
elif [[ $# -eq 3 ]]; then
  USER_NAME="$1"
  PASSWORD="$2"
  ROLE="$3"
elif [[ $# -eq 0 ]]; then
  read -r -s -p "Password: " PASSWORD
  echo
else
  echo "Usage: $0 [username] password [role]" >&2
  echo "   or: $0 password" >&2
  exit 1
fi

if command -v argon2 >/dev/null 2>&1; then
  # argon2 CLI: encode with argon2id
  HASH=$(printf '%s' "$PASSWORD" | argon2 "$(openssl rand -base64 16)" -id -e -t 3 -m 16 -p 4)
elif command -v python3 >/dev/null 2>&1; then
  HASH=$(PASSWORD="$PASSWORD" python3 - <<'PY'
import os, hashlib, secrets
try:
    from argon2 import PasswordHasher
    from argon2.low_level import Type
    ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, type=Type.ID)
    print(ph.hash(os.environ["PASSWORD"]))
except ImportError:
    salt = secrets.token_bytes(16)
    digest = hashlib.sha256(salt + os.environ["PASSWORD"].encode()).hexdigest()
    print("sha256$%s$%s" % (salt.hex(), digest))
PY
)
else
  echo "Need argon2 CLI or python3 to generate a hash." >&2
  exit 1
fi

echo "${USER_NAME}:${HASH}:${ROLE}"
echo "# Append the line above to /etc/kvm/auth.conf or config/auth.conf" >&2
